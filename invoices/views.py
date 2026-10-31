from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .forms import ClientForm, InvoiceForm
from .models import Client, Invoice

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


def plain(value):
    """Decimal -> '10' / '2.5' (no exponent, no trailing zeros)."""
    return format(Decimal(value).normalize(), 'f')


def norm_product(name):
    """'Digital Marketing' / 'digital marketing' / 'digitalmarketing' -> 'digitalmarketing'"""
    return ''.join((name or '').lower().split())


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
            'description': r.get('description', ''),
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
        'grand_total': money(inv.grand_total),
        'advance': money(inv.advance),
        'paid': money(inv.paid),
        'balance': money(inv.balance),
        'detail_url': reverse('invoices:invoice_detail', args=[inv.slug]),
        'edit_url': reverse('invoices:invoice_edit', args=[inv.slug]),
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
        billed = sum((i.grand_total for i in invs), Decimal('0'))
        balance = sum((i.balance for i in invs), Decimal('0'))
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
    """Used by the 'New Client' modal on the invoice page. Returns JSON."""
    form = ClientForm(request.POST)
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
    """'Size: XL; Color: Red'  ->  [{'label': 'Size', 'value': 'XL'}, ...]"""
    out = []
    for part in (text or '').split(';'):
        if ':' in part:
            label, value = part.split(':', 1)
            if label.strip():
                out.append({'label': label.strip(), 'value': value.strip()})
    return out


def custom_to_text(custom):
    return '; '.join(f"{c.get('label', '')}: {c.get('value', '')}" for c in custom or [])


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
            'description': _at(descs, i),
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


def parse_charges(post):
    labels, amts = post.getlist('charge_label'), post.getlist('charge_amount')
    out = []
    for i in range(len(amts)):
        if _at(amts, i) and _at(amts, i) != '0':
            out.append({'label': _at(labels, i) or 'Charge', 'amount': _at(amts, i)})
    return out


# ---------- Invoices ----------
@invoice_admin_required
def invoice_list(request):
    invoices = Invoice.objects.filter(owner=request.user).select_related('client')

    data = {}
    product_labels = defaultdict(Counter)   # normalized key -> counts of each spelling
    for inv in invoices:
        d = invoice_payload(inv, inv.client)
        if inv.balance <= 0:
            status = 'Paid'
        elif inv.paid + inv.advance > 0:
            status = 'Partial'
        else:
            status = 'Unpaid'
        d.update({
            'client_name': inv.client.organization_name,
            'client_contact': inv.client.contact_number,
            'client_address': inv.client.address,
            'reference': inv.reference or '',
            'head_note': inv.head_note or '',
            'terms': inv.terms or '',
            'status': status,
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
from .models import Client, Invoice, InvoiceSettings

@invoice_admin_required
def invoice_form(request, slug=None):
    if slug:
        instance = get_object_or_404(Invoice, slug=slug, owner=request.user)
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
        charges = parse_charges(request.POST)
    else:
        items = instance.items or []
        taxes = instance.taxes or []
        custom_fields = instance.custom_fields or []
        meta_fields = instance.meta_fields or []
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
            inv.charges = charges

            # NEW: did the user press the X button? (a fresh upload always wins)
            remove_sig = (request.POST.get('remove_signature') == '1'
                          and not request.FILES.get('signature'))
            remove_seal = (request.POST.get('remove_seal') == '1'
                           and not request.FILES.get('seal'))

            # NEW: clear it from this invoice.
            # We do NOT delete the file from storage, because the same file
            # may be shared with the default and with other invoices.
            if remove_sig:
                inv.signature = ''
            if remove_seal:
                inv.seal = ''

            # new invoice with no upload: copy the saved defaults
            # NEW: but skip the copy if the user removed it
            if is_new:
                if not request.FILES.get('signature') and not remove_sig and defaults.signature:
                    inv.signature = defaults.signature.name
                if not request.FILES.get('seal') and not remove_seal and defaults.seal:
                    inv.seal = defaults.seal.name
            inv.save()

            # a new upload becomes the default for future invoices
            if request.FILES.get('signature'):
                defaults.signature = inv.signature.name
            elif remove_sig:                      # NEW: removing also clears the default
                defaults.signature = ''
            if request.FILES.get('seal'):
                defaults.seal = inv.seal.name
            elif remove_seal:                     # NEW
                defaults.seal = ''
            defaults.save()

            if is_ajax(request):
                detail_url = reverse('invoices:invoice_detail', args=[inv.slug])
                return JsonResponse({
                    'ok': True,
                    'number': inv.number,
                    'client': inv.client.organization_name,
                    'grand_total': f'{inv.grand_total:,.2f}',
                    'detail_url': detail_url,
                    'download_url': f'{detail_url}?download=1',
                })
            return redirect('invoices:invoice_detail', slug=inv.slug)

    if request.method == 'POST' and is_ajax(request):
        return JsonResponse({'ok': False, 'errors': form_error_list(form)}, status=400)

    clients = Client.objects.filter(owner=request.user)
    clients_json = {
        str(c.pk): {'name': c.organization_name, 'address': c.address,
                    'shipping_address': c.shipping_address}
        for c in clients
    }
    item_rows = [{**it, 'custom_text': custom_to_text(it.get('custom'))} for it in items] or [{}]
    return render(request, 'invoices/invoice_form.html', {
        'form': form,
        'items': item_rows,
        'taxes': taxes,
        'custom_fields': custom_fields,
        'meta_fields': meta_fields,
        'charges': charges,
        'clients_json': clients_json,
        'editing': bool(slug),
        'has_clients': clients.exists(),
        'default_signature': defaults.signature,
        'default_seal': defaults.seal,
    })
@invoice_admin_required
def invoice_detail(request, slug):
    invoice = get_object_or_404(Invoice.objects.select_related('client'), slug=slug, owner=request.user)
    rows = invoice.rows
    has_gst = any(r['tax'] > 0 for r in rows)
    gst_total = invoice.tax_amount
    show_gst = gst_total != 0
    charges = invoice.charge_rows
    shipping, adjustment = invoice.shipping, invoice.adjustment
    summary_rows = (2 + (1 if show_gst else 0) + len(charges)
                    + (1 if shipping else 0) + (1 if adjustment else 0))

    advance = invoice.advance or Decimal('0')
    paid = invoice.paid or Decimal('0')
    grand_total = invoice.grand_total
    received = advance + paid
    due = max(grand_total - received, Decimal('0'))
    overpaid = max(received - grand_total, Decimal('0'))
    is_settled = received > 0 and received >= grand_total

    return render(request, 'invoices/invoice_detail.html', {
        'invoice': invoice,
        'company': COMPANY,
        'gst_rows': rows,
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
        'grand_total': grand_total,
        'balance': invoice.balance,
        'due': due,
        'overpaid': overpaid,
        'is_settled': is_settled,
        'summary_rows': summary_rows,
        'auto_print': request.GET.get('download') == '1',
    })


@invoice_admin_required
@require_POST
def invoice_delete(request, slug):
    get_object_or_404(Invoice, slug=slug, owner=request.user).delete()
    return redirect('invoices:invoice_list')