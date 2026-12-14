from django.urls import path

from . import views

app_name = "plans"

urlpatterns = [
    path("", views.PricingView.as_view(), name="pricing"),
    path("request/new/", views.RequestCreateView.as_view(), name="request_new"),
    path("my/", views.MyRequestsView.as_view(), name="my_requests"),
    path("my/<int:pk>/", views.RequestDetailView.as_view(), name="request_detail"),
    path("my/<int:pk>/continue/", views.ContinueToPaymentView.as_view(), name="request_continue"),
    path("my/<int:pk>/receipt/", views.ReceiptUploadView.as_view(), name="receipt_upload"),
    path("my/<int:pk>/revision/", views.RevisionRequestView.as_view(), name="request_revision"),
    path("my/<int:pk>/renew/", views.RenewRequestView.as_view(), name="request_renew"),
    path(
        "my/<int:pk>/versions/<int:number>/",
        views.VersionDetailView.as_view(),
        name="version_detail",
    ),
    path(
        "files/<int:pk>/versions/<int:number>/pdf/",
        views.VersionPdfView.as_view(),
        name="version_pdf",
    ),
    path("my/<int:pk>/cancel/", views.CancelRequestView.as_view(), name="request_cancel"),
    path(
        "files/<int:pk>/receipts/<int:receipt_pk>/",
        views.ReceiptFileView.as_view(),
        name="receipt_file",
    ),
    path(
        "files/<int:pk>/attachments/<int:attachment_pk>/",
        views.AttachmentFileView.as_view(),
        name="attachment_file",
    ),
]
