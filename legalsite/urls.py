from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("core.urls")),
]

# Uploaded IDs and evidence are NOT served as public files.
# They are opened through /files/<id>/, which checks who is logged in.
