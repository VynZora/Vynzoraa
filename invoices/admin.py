from django.contrib import admin
from .models import Client, Invoice


class OwnerScopedAdmin(admin.ModelAdmin):
    """
    - Sets `owner` automatically to the logged-in user.
    - Non-superusers only see/edit their own records.
    """
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(owner=request.user)

    def save_model(self, request, obj, form, change):
        if not change or not obj.owner_id:
            obj.owner = request.user
        super().save_model(request, obj, form, change)


@admin.register(Client)
class ClientAdmin(OwnerScopedAdmin):
    list_display = ("organization_name", "client_name", "email",
                    "contact_number", "credit_limit", "created_at")
    search_fields = ("organization_name", "client_name", "email", "contact_number", "tax_id")
    list_filter = ("created_at",)
    readonly_fields = ("slug", "created_at")
    exclude = ("owner",)

    def get_exclude(self, request, obj=None):
        # superusers can pick the owner, normal users cannot
        return () if request.user.is_superuser else ("owner",)


@admin.register(Invoice)
class InvoiceAdmin(OwnerScopedAdmin):
    list_display = ("number", "client", "date", "due_date",
                    "grand_total_display", "paid", "balance_display")
    search_fields = ("number", "reference", "client__organization_name")
    list_filter = ("date", "due_date")
    date_hierarchy = "date"
    readonly_fields = ("number", "slug", "created_at",
                       "subtotal_display", "grand_total_display", "balance_display")

    fieldsets = (
        ("Invoice", {"fields": ("client", "number", "date", "due_date", "reference", "head_note")}),
        ("Items", {"fields": ("items",)}),
        ("Extra", {"fields": ("terms", "custom_fields")}),
        ("Amounts", {"fields": ("discount_percent", "taxes", "shipping", "adjustment",
                                "paid", "subtotal_display", "grand_total_display",
                                "balance_display")}),
        ("Signature", {"fields": ("signature",)}),
    )

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if request.user.is_superuser:
            return (("Owner", {"fields": ("owner",)}),) + tuple(fieldsets)
        return fieldsets

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        # normal users can only choose their own clients
        if db_field.name == "client" and not request.user.is_superuser:
            kwargs["queryset"] = Client.objects.filter(owner=request.user)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.display(description="Sub Total")
    def subtotal_display(self, obj):
        return obj.subtotal if obj.pk else "-"

    @admin.display(description="Grand Total")
    def grand_total_display(self, obj):
        return obj.grand_total if obj.pk else "-"

    @admin.display(description="Balance")
    def balance_display(self, obj):
        return obj.balance if obj.pk else "-"