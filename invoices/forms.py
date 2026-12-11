from django import forms
from .models import Client, Invoice, Service


class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = ('organization_name', 'client_name', 'email', 'contact_number',
                  'address', 'shipping_address', 'tax_id', 'business_details', 'credit_limit')
        widgets = {
            'organization_name': forms.TextInput(attrs={'placeholder': 'Organization Name'}),
            'client_name': forms.TextInput(attrs={'placeholder': 'Client Name'}),
            'email': forms.EmailInput(attrs={'placeholder': 'Email'}),
            'contact_number': forms.TextInput(attrs={'placeholder': 'Contact Number'}),
            'address': forms.Textarea(attrs={'rows': 3}),
            'shipping_address': forms.Textarea(attrs={'rows': 3}),
            'tax_id': forms.TextInput(attrs={'placeholder': 'TAX ID'}),
            'business_details': forms.Textarea(attrs={'rows': 2}),
        }


class ServiceForm(forms.ModelForm):
    class Meta:
        model = Service
        fields = ('name', 'sac_code', 'description')
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'Service name'}),
            'sac_code': forms.TextInput(attrs={'placeholder': 'e.g. 998314'}),
            'description': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Default description'}),
        }


class InvoiceForm(forms.ModelForm):
<<<<<<< HEAD
    number = forms.CharField( required=False,max_length=30,label='Invoice Number')

    class Meta:
        model = Invoice
        # items, taxes and custom_fields are read from the page rows in views.py
        fields = ('number','client', 'date', 'due_date', 'reference', 'head_note',
=======
    class Meta:
        model = Invoice
        # items, taxes and custom_fields are read from the page rows in views.py
        fields = ('client', 'date', 'due_date', 'reference', 'head_note',
>>>>>>> origin/main
                  'discount_percent', 'shipping', 'adjustment', 'advance', 'paid',
                  'terms', 'signature', 'seal')
        widgets = {
            'date': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'due_date': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'head_note': forms.Textarea(attrs={'rows': 2}),
            'terms': forms.Textarea(attrs={'rows': 3}),
        }

<<<<<<< HEAD

    def __init__(self, *args, owner=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['client'].queryset = Client.objects.filter(owner=owner)


    def clean_number(self):
        number = self.cleaned_data.get('number', '').strip()

        if number:
            existing = Invoice.objects.filter(number=number)

            if self.instance.pk:
                existing = existing.exclude(pk=self.instance.pk)

            if existing.exists():
                raise forms.ValidationError(
                    'This invoice number already exists.'
                )

        return number
=======
    def __init__(self, *args, owner=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['client'].queryset = Client.objects.filter(owner=owner)
>>>>>>> origin/main
