"""
URL configuration for vynzora_pro project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""


from django.contrib import admin
from django.urls import path, include, re_path
from django.contrib.sitemaps.views import sitemap
from django.views.generic import TemplateView
from django.views.static import serve
from django.http import HttpResponse, JsonResponse
from django.conf import settings
<<<<<<< HEAD
from django.conf.urls.static import static
=======

>>>>>>> origin/main
from vynzora_app.sitemap import (
    StaticViewSitemap,
    BlogSitemap,
    CategorySitemap,
    WebsiteSitemap,
)

sitemaps = {
    'static': StaticViewSitemap,
    'blogs': BlogSitemap,
    'categories': CategorySitemap,
    'websites': WebsiteSitemap,
}


def health_check(request):
    return JsonResponse({'status': 'ok'})


def robots_txt(request):
    content = """
User-agent: *
Disallow: /admin/
Disallow: /secret/
Disallow: /private/
Allow: /static/
Sitemap: https://vynzora.com/sitemap.xml
"""
    return HttpResponse(content.strip(), content_type="text/plain")


urlpatterns = [
    # CKEditor
    path('ckeditor/', include('ckeditor_uploader.urls')),

    # Admin
    path('admin/', admin.site.urls),

    # Main website
    path('', include('invoices.urls')),
    path('', include('vynzora_app.urls')),

    # Health check for Render
    path('health/', health_check, name='health_check'),

    # Sitemap
    path(
        'sitemap.xml',
        sitemap,
        {'sitemaps': sitemaps},
        name='django.contrib.sitemaps.views.sitemap'
    ),

    # Robots.txt
    path('robots.txt', robots_txt, name='robots'),

    # Media files
    re_path(
        r'^media/(?P<path>.*)$',
        serve,
        {'document_root': settings.MEDIA_ROOT}
    ),
]

handler404 = 'vynzora_app.views.page_404'
handler500 = 'vynzora_app.views.page_500'
<<<<<<< HEAD




if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )
=======
>>>>>>> origin/main
