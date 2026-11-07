from django.urls import path
from . import views

app_name = 'invoices'

urlpatterns = [
    path('invoice-login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    

    path('clients/', views.client_list, name='client_list'),
    path('clients/add/', views.client_form, name='client_add'),
    path('clients/quick-add/', views.client_quick_add, name='client_quick_add'),
    path('clients/<slug:slug>/edit/', views.client_form, name='client_edit'),
    path('clients/<slug:slug>/delete/', views.client_delete, name='client_delete'),

    path('invoices/list', views.invoice_list, name='invoice_list'),
    path('invoices/create/', views.invoice_form, name='invoice_create'),   # must stay above the slug paths
    path('invoices/export/', views.invoice_export, name='invoice_export'),
    path('invoices/<slug:slug>/', views.invoice_detail, name='invoice_detail'),
    path('invoices/<slug:slug>/edit/', views.invoice_form, name='invoice_edit'),
    path('invoices/<slug:slug>/delete/', views.invoice_delete, name='invoice_delete'),
    path('invoices/<slug:slug>/cancel/', views.invoice_cancel, name='invoice_cancel'),
    path('invoices/<slug:slug>/duplicate/', views.invoice_duplicate, name='invoice_duplicate'),
path('services/new/', views.service_create, name='service_create'),
path('services/<int:pk>/delete/', views.service_delete, name='service_delete'),

]