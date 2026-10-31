import secrets
import uuid
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import models
from django.utils.text import slugify


def D(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal('0')


def make_slug(base, model):
    """Readable text + random suffix, unique across the table."""
    base = slugify(base)[:40] or 'item'
    while True:
        slug = f'{base}-{uuid.uuid4().hex[:8]}'
        if not model.objects.filter(slug=slug).exists():
            return slug


def make_invoice_number():
    """Random 6 digit number, e.g. INV482913. Retries until it is unique."""
    while True:
        number = f'INV{secrets.randbelow(900000) + 100000}'
        if not Invoice.objects.filter(number=number).exists():
            return number


class Client(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                              related_name='invoice_clients')
    slug = models.SlugField(max_length=80, unique=True, null=True, blank=True, editable=False)
    organization_name = models.CharField(max_length=200)                 # Organization Name *
    client_name = models.CharField(max_length=150, blank=True)           # Client Name
    email = models.EmailField(blank=True)                                # Email
    contact_number = models.CharField(max_length=30, blank=True)         # Contact Number
    address = models.TextField(blank=True)                               # Address
    shipping_address = models.TextField(blank=True)                      # Shipping Address
    tax_id = models.CharField(max_length=50, blank=True)                 # TAX ID
    business_details = models.TextField(blank=True)                      # Business Details
    credit_limit = models.DecimalField(max_digits=12, decimal_places=2, default=0)  # Credit Limit
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['organization_name']

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = make_slug(self.organization_name, Client)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.organization_name


class Invoice(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                              related_name='invoices')
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name='invoices')
    slug = models.SlugField(max_length=80, unique=True, null=True, blank=True, editable=False)

    number = models.CharField(max_length=30, unique=True, blank=True, editable=False)   # Invoice Number (auto, random, unique)
    date = models.DateField()                                   # Invoice Date
    due_date = models.DateField(null=True, blank=True)          # Due Date
    reference = models.CharField(max_length=100, blank=True)    # Reference
    meta_fields = models.JSONField(default=list, blank=True)
    head_note = models.TextField(blank=True)                    # Head Note

    # Items (Product, Description, Unit, HSN Code, Qty, Rate, GST % per item, plus custom fields per item):
    # [{"product": "", "description": "", "unit": "", "hsn": "", "qty": "1", "rate": "100",
    #   "tax": "18", "custom": [{"label": "Size", "value": "XL"}]}]
    items = models.JSONField(default=list, blank=True)

    terms = models.TextField(blank=True)                        # Terms and Conditions

    # Invoice level Custom Field: [{"label": "PO Number", "value": "PO-123"}]
    custom_fields = models.JSONField(default=list, blank=True)

    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)   # Discount (%)

    # OLD invoice-level tax rows, kept so invoices saved before per-item GST still work:
    # [{"name": "GST", "percent": "18"}]
    taxes = models.JSONField(default=list, blank=True)

    # Other charges (packing, handling...): [{"label": "Packing", "amount": "50"}]
    charges = models.JSONField(default=list, blank=True)

    shipping = models.DecimalField(max_digits=12, decimal_places=2, default=0)          # Shipping Charges
    adjustment = models.DecimalField(max_digits=12, decimal_places=2, default=0,
                                     help_text='Use a negative value to round down')    # Adjustment/Round Off
    advance = models.DecimalField(max_digits=12, decimal_places=2, default=0)           # Advance (received before / with the order)
    paid = models.DecimalField(max_digits=12, decimal_places=2, default=0)              # Paid

    # Company signature image shown at the bottom of the invoice
    signature = models.ImageField(upload_to='invoice_signatures/', blank=True, null=True)
    seal = models.ImageField(upload_to='invoice_seals/', blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-id']

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = make_slug('invoice', Invoice)
        if not self.number:
            self.number = make_invoice_number()      # random + unique, set once, never changes
        super().save(*args, **kwargs)

    def __str__(self):
        return self.number

    # ---------- items ----------
    @property
    def rows(self):
        disc = D(self.discount_percent)
        out = []
        for it in self.items or []:
            qty, rate, tax = D(it.get('qty')), D(it.get('rate')), D(it.get('tax'))
            amount = qty * rate
            # discount applies to each line before its own GST
            gst = amount * (1 - disc / 100) * tax / 100
            out.append({**it, 'qty': qty, 'rate': rate, 'amount': amount,
                        'tax': tax, 'gst': gst, 'custom': it.get('custom') or []})
        return out

    @property
    def subtotal(self):
        return sum((r['amount'] for r in self.rows), Decimal('0'))          # Sub Total

    @property
    def discount_amount(self):
        return self.subtotal * self.discount_percent / 100

    # ---------- GST / tax ----------
    @property
    def gst_total(self):
        """Per-item GST added up."""
        return sum((r['gst'] for r in self.rows), Decimal('0'))

    @property
    def tax_rows(self):
        """Old invoice-level taxes (only present on invoices saved before per-item GST)."""
        taxable = self.subtotal - self.discount_amount
        out = []
        for t in self.taxes or []:
            pct = D(t.get('percent'))
            out.append({'name': t.get('name') or 'Tax', 'percent': pct,
                        'amount': taxable * pct / 100})
        return out

    @property
    def tax_amount(self):
        """Per-item GST + any old invoice-level tax."""
        return self.gst_total + sum((t['amount'] for t in self.tax_rows), Decimal('0'))

    # ---------- other charges ----------
    @property
    def charge_rows(self):
        out = []
        for c in self.charges or []:
            amt = D(c.get('amount'))
            if amt != 0:
                out.append({'label': c.get('label') or 'Charge', 'amount': amt})
        return out

    @property
    def charges_total(self):
        return sum((c['amount'] for c in self.charge_rows), Decimal('0'))

    # ---------- totals ----------
    @property
    def grand_total(self):
        return (self.subtotal - self.discount_amount + self.tax_amount
                + self.shipping + self.charges_total + self.adjustment)      # Grand Total

    @property
    def balance(self):
        return self.grand_total - self.advance - self.paid                   # Balance (after advance and paid)



class InvoiceSettings(models.Model):
   
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                 related_name='invoice_settings')
    signature = models.ImageField(upload_to='invoice_signatures/', blank=True, null=True)
    seal = models.ImageField(upload_to='invoice_seals/', blank=True, null=True)