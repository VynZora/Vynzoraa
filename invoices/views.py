import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import wraps
from html import unescape
import calendar
import nh3  # pip install nh3
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import strip_tags
from django.views.decorators.http import require_POST
from io import BytesIO
from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from .forms import ClientForm, InvoiceForm, ServiceForm
from .models import Client, Invoice, InvoiceSettings, Service, PAYMENT_MODES  # CHANGED
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
INVOICE_GROUP = 'Invoice Admin'

# ---- Your company details, shown as "Supplier" and the logo on every invoice ----
COMPANY = {
    'name': 'VynZora',
    'address': '5/257A8, FACT Kalamassery Kochi, Kerala 683104, India',
    'phone': '+91 8590627934',
    'email': 'support@vynzora.com',
    'web': 'www.vynzora.com',
    'logo': '',
    # optional:
    # 'payment': 'Bank: HDFC Bank\nA/C No: 0000000000\nIFSC: HDFC0000000\nUPI: yourname@upi',
    # 'terms': 'Payment is due within 15 days. Goods once sold will not be taken back.',
    # 'signature': '/static/signature.png',
}


def is_invoice_admin(user):
    return user.is_authenticated and user.groups.filter(name=INVOICE_GROUP).exists()


def invoice_admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_invoice_admin(request.user):
            return redirect('invoices:login')
        return view(request, *args, **kwargs)
    return wrapper


def is_ajax(request):
    return request.headers.get('x-requested-with') == 'XMLHttpRequest'


def form_error_list(form):
    """Flatten Django form errors into a list of readable strings."""
    out = []
    for field, errs in form.errors.items():
        label = '' if field == '__all__' else f"{form.fields[field].label or field}: "
        for e in errs:
            out.append(f'{label}{e}')
    return out


def money(value):
    return f'{value:,.2f}'

def round_total(value):
    """11999.99 -> 12000 (nearest rupee)."""
    return Decimal(value).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

def plain(value):
    """Decimal -> '10' / '2.5' (no exponent, no trailing zeros)."""
    return format(Decimal(value).normalize(), 'f')


def norm_product(name):
    """'Digital Marketing' / 'digital marketing' / 'digitalmarketing' -> 'digitalmarketing'"""
    return ''.join((name or '').lower().split())


# ---------- Rich text (item descriptions written in the editor) ----------
ALLOWED_TAGS = {'p', 'br', 'strong', 'b', 'em', 'i', 'u', 'ul', 'ol', 'li', 'a', 'blockquote'}


def clean_html(value):
    """Keep only simple formatting (bold, italic, lists, links).
    Anything else (scripts, styles, event handlers) is removed, so the result
    is safe to print on the invoice with |safe."""
    value = (value or '').strip()
    if not value:
        return ''
    return nh3.clean(
        value,
        tags=ALLOWED_TAGS,
        attributes={'a': {'href'}},
        url_schemes={'http', 'https', 'mailto', 'tel'},
    ).strip()


def plain_text(value):
    """HTML description -> plain text (used for the list pages and the Excel export)."""
    text = re.sub(r'</(p|li|blockquote)>|<br\s*/?>', '\n', value or '', flags=re.I)
    return unescape(strip_tags(text)).strip()


def clean_mode(value, amount):  # NEW
    """Keep a payment mode only if it is a valid choice AND money was actually received."""
    valid = {code for code, _ in PAYMENT_MODES}
    return value if (value in valid and (amount or Decimal('0')) > 0) else ''


def invoice_status(inv):
    """One place that decides the status label shown everywhere."""
    if inv.is_cancelled:
        return 'Cancelled'
    balance = round_total(inv.grand_total) - (inv.paid + inv.advance)
    if balance <= 0:
        return 'Received'
    if inv.paid + inv.advance > 0:
        return 'Partially Received'
    return 'Not Received'


def invoice_payload(inv, client):
    """What the client-list modal needs to show one invoice card."""
    taxes = []
    if inv.gst_total:
        taxes.append({'name': 'GST (combined)', 'percent': '', 'amount': money(inv.gst_total)})
    taxes += [{'name': t['name'], 'percent': plain(t['percent']), 'amount': money(t['amount'])}
              for t in inv.tax_rows]
    taxes += [{'name': c['label'], 'percent': '', 'amount': money(c['amount'])}
              for c in inv.charge_rows]
    return {
        'slug': inv.slug,
        'number': inv.number,
        'date': inv.date.strftime('%d-%m-%Y'),
        'due_date': inv.due_date.strftime('%d-%m-%Y') if inv.due_date else '',
        'items': [{
            'product': r.get('product', ''),
            'description': plain_text(r.get('description', '')),   # editor HTML -> plain text for the lists
            'unit': r.get('unit', ''),
            'hsn': r.get('hsn', ''),
            'qty': plain(r['qty']),
            'rate': money(r['rate']),
            'tax': plain(r['tax']),
            'gst': money(r['gst']),
            'amount': money(r['amount']),
            'custom': r['custom'],
        } for r in inv.rows],
        'taxable': money(inv.subtotal - inv.discount_amount),
        'taxes': taxes,
        'tax_total': money(inv.tax_amount),
        'grand_total': money(round_total(inv.grand_total)),
        'advance': money(inv.advance),
        'paid': money(inv.paid),
        'balance': money(round_total(inv.grand_total) - inv.advance - inv.paid),
        'advance_mode': inv.get_advance_mode_display(),   # NEW ('' when not set)
        'paid_mode': inv.get_paid_mode_display(),         # NEW
        'payment_ref': inv.payment_ref,                   # NEW
        'status': invoice_status(inv),
        'detail_url': reverse('invoices:invoice_detail', args=[inv.slug]),
        'edit_url': reverse('invoices:invoice_edit', args=[inv.slug]),
        'cancel_url': reverse('invoices:invoice_cancel', args=[inv.slug]),
        'duplicate_url': reverse('invoices:invoice_duplicate', args=[inv.slug]),
    }


# ---------- Login ----------
def login_view(request):
    if is_invoice_admin(request.user):
        return redirect('invoices:invoice_create')
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.get_user()
        if is_invoice_admin(user):
            login(request, user)
            return redirect('invoices:invoice_create')
        form.add_error(None, 'This account does not have invoice access.')
    return render(request, 'invoices/login.html', {'form': form})


@require_POST
def logout_view(request):
    logout(request)
    return redirect('invoices:login')


# ---------- Home (no dashboard page: go straight to the invoice form) ----------
@invoice_admin_required
def invoice_dashboard(request):
    return redirect('invoices:invoice_create')


# ---------- Clients ----------
@invoice_admin_required
def client_list(request):
    q = request.GET.get('q', '').strip()

    clients = Client.objects.filter(owner=request.user)
    if q:
        clients = clients.filter(Q(organization_name__icontains=q) | Q(client_name__icontains=q)
                                 | Q(email__icontains=q) | Q(contact_number__icontains=q))
    clients = clients.prefetch_related('invoices')

    rows, client_data = [], {}
    for c in clients:
        invs = list(c.invoices.all())
        active = [i for i in invs if not i.is_cancelled]  # cancelled invoices don't count
        billed = sum((i.grand_total for i in active), Decimal('0'))
        balance = sum((i.balance for i in active), Decimal('0'))
        rows.append({'client': c, 'count': len(invs), 'billed': billed, 'balance': balance})
        client_data[str(c.pk)] = {
            'slug': c.slug,
            'edit_url': reverse('invoices:client_edit', args=[c.slug]),
            'new_invoice_url': f"{reverse('invoices:invoice_create')}?client={c.pk}",
            'organization_name': c.organization_name,
            'client_name': c.client_name,
            'email': c.email,
            'contact_number': c.contact_number,
            'address': c.address,
            'shipping_address': c.shipping_address,
            'tax_id': c.tax_id,
            'business_details': c.business_details,
            'credit_limit': money(c.credit_limit),
            'credit_limit_raw': str(c.credit_limit if c.credit_limit is not None else ''),
            'billed': money(billed),
            'balance': money(balance),
            'invoices': [invoice_payload(i, c) for i in invs],
        }

    return render(request, 'invoices/client_list.html', {
        'rows': rows,
        'q': q,
        'client_data': client_data,
    })


@invoice_admin_required
def client_form(request, slug=None):
    instance = get_object_or_404(Client, slug=slug, owner=request.user) if slug else None
    form = ClientForm(request.POST or None, instance=instance)
    if request.method == 'POST':
        if form.is_valid():
            client = form.save(commit=False)
            client.owner = request.user
            client.save()
            messages.success(request, 'Client saved.')
            if is_ajax(request):
                return JsonResponse({'ok': True})
            return redirect(request.GET.get('next') or 'invoices:client_list')
        if is_ajax(request):
            return JsonResponse({'ok': False, 'errors': form_error_list(form)}, status=400)
    return render(request, 'invoices/client_form.html', {'form': form, 'editing': bool(slug)})


@invoice_admin_required
@require_POST
def client_quick_add(request):
    """Used by the 'New Client' modal on the invoice page. Returns JSON.
    The modal no longer has a Credit Limit box, so default it to 0 here."""
    data = request.POST.copy()
    if not data.get('credit_limit'):
        data['credit_limit'] = '0'
    form = ClientForm(data)
    if form.is_valid():
        client = form.save(commit=False)
        client.owner = request.user
        client.save()
        return JsonResponse({
            'ok': True,
            'id': client.pk,
            'name': client.organization_name,
            'address': client.address,
            'shipping_address': client.shipping_address,
            'tax_id': client.tax_id,
        })
    return JsonResponse({'ok': False, 'errors': form_error_list(form)}, status=400)


@invoice_admin_required
@require_POST
def client_delete(request, slug):
    client = get_object_or_404(Client, slug=slug, owner=request.user)
    if client.invoices.exists():
        messages.error(request, 'This client has invoices and cannot be deleted.')
    else:
        client.delete()
        messages.success(request, 'Client deleted.')
    return redirect('invoices:client_list')

# ---------- Invoice helpers ----------
def _at(lst, i):
    return lst[i].strip() if i < len(lst) else ''


def text_to_custom(text):
    """'Size: XL; Color: Red'  ->  [{'label': 'Size', 'value': 'XL'}, ...]
    A part typed without a colon (e.g. 'Gold plan') is kept too, as a value with no label."""
    out = []
    for part in (text or '').split(';'):
        part = part.strip()
        if not part:
            continue
        if ':' in part:
            label, value = part.split(':', 1)
            if label.strip() or value.strip():
                out.append({'label': label.strip(), 'value': value.strip()})
        else:
            out.append({'label': '', 'value': part})
    return out


def custom_to_text(custom):
    """Back to the text shown in the form box (no ': ' when there is no label)."""
    parts = []
    for c in custom or []:
        label, value = c.get('label', ''), c.get('value', '')
        parts.append(f'{label}: {value}' if label else value)
    return '; '.join(parts)


def parse_items(post):
    products = post.getlist('product')
    descs, units = post.getlist('description'), post.getlist('unit')
    hsns, qtys, rates = post.getlist('hsn'), post.getlist('qty'), post.getlist('rate')
    item_taxes = post.getlist('item_tax')
    customs = post.getlist('item_custom')
    items = []
    for i in range(len(products)):
        if not _at(products, i):
            continue
        items.append({
            'product': _at(products, i),
            'description': clean_html(_at(descs, i)),   # rich text from the editor, cleaned
            'unit': _at(units, i),
            'hsn': _at(hsns, i),
            'qty': _at(qtys, i) or '0',
            'rate': _at(rates, i) or '0',
            'tax': _at(item_taxes, i) or '0',
            'custom': text_to_custom(_at(customs, i)),
        })
    return items


def parse_taxes(post):
    names, pcts = post.getlist('tax_name'), post.getlist('tax_percent')
    out = []
    for i in range(len(pcts)):
        pct = _at(pcts, i)
        if not pct or pct == '0':
            continue
        out.append({'name': _at(names, i) or 'Tax', 'percent': pct})
    return out


def parse_custom_fields(post):
    labels, values = post.getlist('cf_label'), post.getlist('cf_value')
    out = []
    for i in range(len(labels)):
        if _at(labels, i):
            out.append({'label': _at(labels, i), 'value': _at(values, i)})
    return out


def parse_meta_fields(post):
    """Custom label/value rows shown under Date on the invoice (e.g. Customer GST)."""
    labels, values = post.getlist('mf_label'), post.getlist('mf_value')
    out = []
    for i in range(len(labels)):
        if _at(labels, i):
            out.append({'label': _at(labels, i), 'value': _at(values, i)})
    return out


def parse_extra_fields(post):  # NEW
    """Additional Fields: any label + value rows (Account No, IFSC, UPI ID, anything).
    Separate from Custom Field, so it can be printed in its own block."""
    labels, values = post.getlist('ef_label'), post.getlist('ef_value')
    out = []
    for i in range(len(labels)):
        if _at(labels, i):
            out.append({'label': _at(labels, i), 'value': _at(values, i)})
    return out


def parse_charges(post, items):
    """
    Other Charges: each row is a label + value + type (fixed ₹ or percent %).
    A percent charge is converted to a rupee amount here, so the model and the
    invoice pages keep reading 'amount' exactly as before.
    Percent base = sub total - discount (before GST / shipping).
    """
    labels = post.getlist('charge_label')
    types = post.getlist('charge_type')
    vals = post.getlist('charge_amount')

    try:
        disc = Decimal(post.get('discount_percent') or '0')
    except InvalidOperation:
        disc = Decimal('0')

    sub = Decimal('0')
    for it in items:
        try:
            sub += Decimal(it['qty']) * Decimal(it['rate'])
        except InvalidOperation:
            pass
    base = sub - sub * disc / 100

    out = []
    for i in range(len(vals)):
        raw = _at(vals, i)
        if not raw or raw == '0':
            continue
        try:
            v = Decimal(raw)
        except InvalidOperation:
            continue
        kind = 'percent' if _at(types, i) == 'percent' else 'fixed'
        amount = (base * v / 100).quantize(Decimal('0.01')) if kind == 'percent' else v
        out.append({
            'label': _at(labels, i) or 'Charge',
            'type': kind,
            'value': raw,           # what the user typed (e.g. 5)
            'amount': str(amount),  # resolved ₹ amount used for totals
        })
    return out


# ---------- Invoices ----------
@invoice_admin_required
def invoice_list(request):
    invoices = Invoice.objects.filter(owner=request.user).select_related('client')

    data = {}
    product_labels = defaultdict(Counter)   # normalized key -> counts of each spelling
    for inv in invoices:
        d = invoice_payload(inv, inv.client)   # already contains status, cancel_url, duplicate_url
        d.update({
            'client_name': inv.client.organization_name,
            'client_contact': inv.client.contact_number,
            'client_address': inv.client.address,
            'reference': inv.reference or '',
            'head_note': inv.head_note or '',
            'terms': inv.terms or '',
            'subtotal': money(inv.subtotal),
            'discount': money(inv.discount_amount),
            'shipping': money(inv.shipping),
            'adjustment': money(inv.adjustment),
        })
        data[inv.slug] = d
        for it in inv.items or []:
            name = (it.get('product') or '').strip()
            if name:
                product_labels[norm_product(name)][' '.join(name.split())] += 1

    # one suggestion per product; label = the spelling used most often
    filter_products = sorted(
        ({'key': k, 'label': c.most_common(1)[0][0]} for k, c in product_labels.items()),
        key=lambda p: p['label'].lower(),
    )

    return render(request, 'invoices/invoice_list.html', {
        'invoices': invoices,
        'invoice_data': data,
        'filter_clients': Client.objects.filter(owner=request.user),
        'filter_products': filter_products,
    })


@invoice_admin_required
def invoice_form(request, slug=None):
    if slug:
        instance = get_object_or_404(Invoice, slug=slug, owner=request.user)
        if instance.is_cancelled:  # cancelled invoices can't be edited
            messages.error(request, 'A cancelled invoice cannot be edited.')
            return redirect('invoices:invoice_list')
    else:
        instance = Invoice(owner=request.user, date=date.today())
        cid = request.GET.get('client', '')
        if cid.isdigit():
            pre = Client.objects.filter(pk=int(cid), owner=request.user).first()
            if pre:
                instance.client = pre

    defaults, _ = InvoiceSettings.objects.get_or_create(owner=request.user)

    form = InvoiceForm(request.POST or None, request.FILES or None,
                       instance=instance, owner=request.user)

    if request.method == 'POST':
        items = parse_items(request.POST)
        taxes = parse_taxes(request.POST)
        custom_fields = parse_custom_fields(request.POST)
        meta_fields = parse_meta_fields(request.POST)
        extra_fields = parse_extra_fields(request.POST)   # NEW
        charges = parse_charges(request.POST, items)   # needs items for % charges
    else:
        items = instance.items or []
        taxes = instance.taxes or []
        custom_fields = instance.custom_fields or []
        meta_fields = instance.meta_fields or []
        extra_fields = instance.extra_fields or []        # NEW
        charges = instance.charges or []

    if request.method == 'POST' and form.is_valid():
        if not items:
            form.add_error(None, 'Add at least one item.')
        else:
            is_new = instance.pk is None
            inv = form.save(commit=False)
            inv.owner = request.user
            inv.items = items
            inv.taxes = taxes
            inv.custom_fields = custom_fields
            inv.meta_fields = meta_fields
            inv.extra_fields = extra_fields               # NEW
            inv.charges = charges

            # mode of payment (only kept when that amount is greater than 0)
            inv.advance_mode = clean_mode(request.POST.get('advance_mode'), inv.advance)
            inv.paid_mode = clean_mode(request.POST.get('paid_mode'), inv.paid)
            has_money = (inv.advance or Decimal('0')) > 0 or (inv.paid or Decimal('0')) > 0
            inv.payment_ref = (request.POST.get('payment_ref') or '').strip()[:100] if has_money else ''

            # did the user press the X button? (a fresh upload always wins)
            remove_sig = (request.POST.get('remove_signature') == '1'
                          and not request.FILES.get('signature'))
            remove_seal = (request.POST.get('remove_seal') == '1'
                           and not request.FILES.get('seal'))

            # clear it from this invoice.
            # We do NOT delete the file from storage, because the same file
            # may be shared with the default and with other invoices.
            if remove_sig:
                inv.signature = ''
            if remove_seal:
                inv.seal = ''

            # new invoice with no upload: copy the saved defaults
            # but skip the copy if the user removed it
            if is_new:
                if not request.FILES.get('signature') and not remove_sig and defaults.signature:
                    inv.signature = defaults.signature.name
                if not request.FILES.get('seal') and not remove_seal and defaults.seal:
                    inv.seal = defaults.seal.name
            inv.save()

            # a new upload becomes the default for future invoices
            if request.FILES.get('signature'):
                defaults.signature = inv.signature.name
            elif remove_sig:                      # removing also clears the default
                defaults.signature = ''
            if request.FILES.get('seal'):
                defaults.seal = inv.seal.name
            elif remove_seal:
                defaults.seal = ''
            defaults.save()

            if is_ajax(request):
                detail_url = reverse('invoices:invoice_detail', args=[inv.slug])
                return JsonResponse({
                    'ok': True,
                    'number': inv.number,
                    'client': inv.client.organization_name,
                    'grand_total': f'{round_total(inv.grand_total):,.2f}',
                    'detail_url': detail_url,
                    'download_url': f'{detail_url}?download=1',
                })
            return redirect('invoices:invoice_detail', slug=inv.slug)

    if request.method == 'POST' and is_ajax(request):
        return JsonResponse({'ok': False, 'errors': form_error_list(form)}, status=400)

    clients = Client.objects.filter(owner=request.user)
    clients_json = {
        str(c.pk): {'name': c.organization_name, 'address': c.address,
                    'shipping_address': c.shipping_address,
                    'tax_id': c.tax_id}                     # client's GST, shown when selected
        for c in clients
    }
    # services for the Product dropdown
    services_json = [{
        'id': s.pk, 'name': s.name, 'sac': s.sac_code, 'description': s.description,
    } for s in Service.objects.filter(owner=request.user)]

    item_rows = [{**it, 'custom_text': custom_to_text(it.get('custom'))} for it in items] or [{}]
    return render(request, 'invoices/invoice_form.html', {
        'form': form,
        'items': item_rows,
        'taxes': taxes,
        'custom_fields': custom_fields,
        'meta_fields': meta_fields,
        'extra_fields': extra_fields,     # NEW
        'charges': charges,
        'clients_json': clients_json,
        'services_json': services_json,
        'payment_modes': PAYMENT_MODES,
        'editing': bool(slug),
        'has_clients': clients.exists(),
        'default_signature': defaults.signature,
        'default_seal': defaults.seal,
    })


_ONES = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten',
         'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen',
         'Eighteen', 'Nineteen']
_TENS = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']


def _words(n):
    """Whole number to words, Indian system (thousand, lakh, crore)."""
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + (' ' + _ONES[n % 10] if n % 10 else '')
    if n < 1000:
        return _ONES[n // 100] + ' Hundred' + (' ' + _words(n % 100) if n % 100 else '')
    for div, name in ((10**7, 'Crore'), (10**5, 'Lakh'), (1000, 'Thousand')):
        if n >= div:
            q, r = divmod(n, div)
            return _words(q) + ' ' + name + (' ' + _words(r) if r else '')


def amount_in_words(value):
    """5900 -> 'Rupees Five Thousand Nine Hundred Only.'"""
    value = abs(Decimal(value)).quantize(Decimal('0.01'))
    rupees = int(value)
    paise = int((value - rupees) * 100)
    text = 'Rupees ' + (_words(rupees) if rupees else 'Zero')
    if paise:
        text += ' and ' + _words(paise) + ' Paise'
    return text + ' Only.'


@invoice_admin_required
def invoice_detail(request, slug):
    invoice = get_object_or_404(Invoice.objects.select_related('client'), slug=slug, owner=request.user)
    rows = invoice.rows
    has_gst = any(r['tax'] > 0 for r in rows)
    # description printed on the invoice: cleaned HTML (old plain-text descriptions still work)
    gst_rows = [{**r, 'desc_html': clean_html(r.get('description', ''))} for r in rows]
    gst_total = invoice.tax_amount
    show_gst = gst_total != 0
    # add the typed percentage (e.g. 9) to each charge so the page can show "SGST (9%)"
    raw_charges = invoice.charges or []
    charges = []
    for i, c in enumerate(invoice.charge_rows):
        raw = raw_charges[i] if i < len(raw_charges) else {}
        pct = ''
        if raw.get('type') == 'percent':
            try:
                pct = plain(Decimal(str(raw.get('value'))))
            except (InvalidOperation, ValueError):
                pct = ''
        charges.append({**c, 'percent': pct})
    shipping, adjustment = invoice.shipping, invoice.adjustment
    summary_rows = (2 + (1 if show_gst else 0) + len(charges)
                    + (1 if shipping else 0) + (1 if adjustment else 0))

    advance = invoice.advance or Decimal('0')
    paid = invoice.paid or Decimal('0')
    raw_total = invoice.grand_total
    grand_total = round_total(raw_total)
    round_off = grand_total - raw_total
    received = advance + paid
    due = max(grand_total - received, Decimal('0'))
    overpaid = max(received - grand_total, Decimal('0'))
    is_settled = received > 0 and received >= grand_total

    # advance-only invoice: the words box shows the advance received, not the grand total
    advance_only = advance > 0 and paid <= 0
    words_amount = advance if advance_only else grand_total
    words_label = '' if advance_only else 'Amount in Words'
        # billing-related meta fields (e.g. Next Billing Date) are also shown under Amount Received
    BILLING_KEYS = ('billing', 'renew', 'next due', 'next payment')
    billing_meta = [
        m for m in (invoice.meta_fields or [])
        if (m.get('label') or '').strip()
        and any(k in m['label'].strip().lower() for k in BILLING_KEYS)
    ]
    return render(request, 'invoices/invoice_detail.html', {
        'invoice': invoice,
        'company': COMPANY,
        'gst_rows': gst_rows,
        'gst_total': gst_total,
        'has_gst': has_gst,
        'show_gst': show_gst,
        'charges': charges,
        'pay_span': 3 if has_gst else 2,
        'lab_span': 2 if has_gst else 1,
        'shipping': shipping,
        'adjustment': adjustment,
        'advance': advance,
        'paid': paid,
        'balance': grand_total - advance - paid,
        'round_off': round_off,
        'due': due,
        'grand_total': grand_total,
        'amount_words': amount_in_words(words_amount),
        'words_label': words_label,
        'advance_only' : advance_only,
        'overpaid': overpaid,
        'is_settled': is_settled,
        'is_cancelled': invoice.is_cancelled,
        'billing_meta' : billing_meta,
        'summary_rows': summary_rows,
        'auto_print': request.GET.get('download') == '1',
    })


@invoice_admin_required
@require_POST
def invoice_cancel(request, slug):
    inv = get_object_or_404(Invoice, slug=slug, owner=request.user)
    if inv.is_cancelled:
        messages.info(request, f'Invoice {inv.number} is already cancelled.')
    else:
        inv.is_cancelled = True
        inv.save()
        messages.success(request, f'Invoice {inv.number} has been cancelled.')
    return redirect('invoices:invoice_list')


@invoice_admin_required
@require_POST
def invoice_duplicate(request, slug):
    """Copy an invoice. The copy gets a brand new invoice number, the month picked
    in the Duplicate popup (blank = current month), no payments, and opens in the
    edit page so it can be adjusted.
    extra_fields are copied along with the rest of the row."""
    src = get_object_or_404(Invoice, slug=slug, owner=request.user)

    # month picked in the popup ("YYYY-MM"); blank or invalid = today
    new_date = date.today()
    m = re.match(r'^(\d{4})-(\d{2})$', request.POST.get('month', ''))
    if m and 1 <= int(m.group(2)) <= 12:
        y, mo = int(m.group(1)), int(m.group(2))
        new_date = date(y, mo, min(date.today().day, calendar.monthrange(y, mo)[1]))

    new = get_object_or_404(Invoice, pk=src.pk)   # fresh copy of the same row
    new.pk = None
    new.id = None
    new._state.adding = True
    new.slug = ''          # regenerated on save
    new.number = ''        # regenerated on save -> number uses the new date's month
    new.date = new_date
    # keep the same payment terms (days between date and due date)
    new.due_date = (new_date + (src.due_date - src.date)) if src.due_date else None
    new.advance = Decimal('0')
    new.paid = Decimal('0')
    new.advance_mode = ''     # payments are not copied, so neither are their modes
    new.paid_mode = ''
    new.payment_ref = ''
    new.is_cancelled = False
    new.save()

    messages.success(request, f'Invoice {src.number} copied as {new.number}.')
    return redirect('invoices:invoice_edit', slug=new.slug)

@invoice_admin_required
@require_POST
def invoice_delete(request, slug):
    get_object_or_404(Invoice, slug=slug, owner=request.user).delete()
    return redirect('invoices:invoice_list')


# ---------- Services (create + delete only, used from the Product dropdown) ----------
@invoice_admin_required
@require_POST
def service_create(request):
    form = ServiceForm(request.POST)
    if form.is_valid():
        s = form.save(commit=False)
        s.owner = request.user
        s.save()
        return JsonResponse({'ok': True, 'id': s.pk, 'name': s.name,
                             'sac': s.sac_code, 'description': s.description})
    return JsonResponse({'ok': False, 'errors': form_error_list(form)}, status=400)


@invoice_admin_required
@require_POST
def service_delete(request, pk):
    # Invoice items store plain text, so deleting a service never breaks old invoices.
    get_object_or_404(Service, pk=pk, owner=request.user).delete()
    return JsonResponse({'ok': True})


@invoice_admin_required
@require_POST
def invoice_export(request):
    """Excel file of the invoices the user sees on the list page (after filters)."""
    slugs = request.POST.getlist('slugs')
    invs = (Invoice.objects.filter(owner=request.user, slug__in=slugs)
            .select_related('client').order_by('-date', '-pk'))

    f = lambda v: float(v or 0)
    head_fill = PatternFill('solid', fgColor='667EEA')
    head_font = Font(bold=True, color='FFFFFF')
    money_fmt = '#,##0.00'

    wb = Workbook()

    # ---------- Sheet 1: one row per invoice ----------
    ws = wb.active
    ws.title = 'Invoices'
    heads = ['Invoice No', 'Client', 'Client GST', 'Contact', 'Created Date', 'Due Date', 'Reference',
             'Sub Total', 'Discount', 'GST', 'Shipping', 'Adjustment', 'Grand Total',
             'Advance', 'Paid', 'Balance', 'Advance Mode', 'Paid Mode', 'Payment Ref', 'Status']
    ws.append(heads)

    totals = {k: 0.0 for k in ('sub', 'disc', 'gst', 'ship', 'adj', 'grand', 'adv', 'paid', 'bal')}
    for inv in invs:
        c = inv.client
        row = [
            inv.number, c.organization_name, c.tax_id or '', c.contact_number or '',
            inv.date, inv.due_date, inv.reference or '',
            f(inv.subtotal), f(inv.discount_amount), f(inv.tax_amount), f(inv.shipping),
            f(inv.adjustment), f(round_total(inv.grand_total)), f(inv.advance), f(inv.paid),
            f(round_total(inv.grand_total) - inv.advance - inv.paid),
            inv.get_advance_mode_display(), inv.get_paid_mode_display(),
            inv.payment_ref or '', invoice_status(inv),
        ]
        ws.append(row)
        if not inv.is_cancelled:   # cancelled invoices are left out of the totals
            for k, v in zip(totals, row[7:16]):
                totals[k] += v

    ws.append([''] + [''] * 6 + list(totals.values()))
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)

    for col in range(5, 7):                      # date columns
        for r in range(2, ws.max_row):
            ws.cell(r, col).number_format = 'DD-MM-YYYY'
    for col in range(8, 17):                     # money columns
        for r in range(2, ws.max_row + 1):
            ws.cell(r, col).number_format = money_fmt

    # ---------- Sheet 2: one row per line item ----------
    wi = wb.create_sheet('Items')
    wi.append(['Invoice No', 'Client', 'Date', 'Product', 'Description', 'SAC / HSN',
               'Qty', 'Unit', 'Rate', 'GST %', 'GST', 'Amount'])
    for inv in invs:
        for r in inv.rows:
            wi.append([inv.number, inv.client.organization_name, inv.date,
                       r.get('product', ''), plain_text(r.get('description', '')), r.get('hsn', ''),
                       f(r['qty']), r.get('unit', ''), f(r['rate']), f(r['tax']),
                       f(r['gst']), f(r['amount'])])
    for r in range(2, wi.max_row + 1):
        wi.cell(r, 3).number_format = 'DD-MM-YYYY'
        for col in (9, 11, 12):
            wi.cell(r, col).number_format = money_fmt

    # ---------- shared styling ----------
    for sheet in (ws, wi):
        for cell in sheet[1]:
            cell.fill, cell.font = head_fill, head_font
            cell.alignment = Alignment(horizontal='center', vertical='center')
        sheet.freeze_panes = 'A2'
        for i, col in enumerate(sheet.columns, 1):
            width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
            sheet.column_dimensions[get_column_letter(i)].width = min(max(width + 3, 12), 45)

    buf = BytesIO()
    wb.save(buf)
    resp = HttpResponse(
        buf.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="invoices_{date.today():%Y-%m-%d}.xlsx"'
    return resp