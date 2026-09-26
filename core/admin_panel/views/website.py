from admin_panel.mixins import AdminPermissionRequiredMixin
from admin_panel.services import log_admin_action
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.views.generic import DeleteView, DetailView, ListView
from website.models import Contact, Newsletter


class ContactListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "website.view_contact"
    model = Contact
    template_name = "admin_panel/website/contact_list.html"
    context_object_name = "contacts"
    paginate_by = 25

    def get_queryset(self):
        qs = Contact.objects.all().order_by("-created_at")
        status = self.request.GET.get("status")
        if status == "unread":
            qs = qs.filter(is_read=False)
        elif status == "read":
            qs = qs.filter(is_read=True)
        return qs


class ContactDetailView(AdminPermissionRequiredMixin, DetailView):
    permission_required = "website.view_contact"
    model = Contact
    template_name = "admin_panel/website/contact_detail.html"
    context_object_name = "contact"

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        if not obj.is_read:
            obj.is_read = True
            obj.save(update_fields=["is_read"])
        return obj


class ContactDeleteView(AdminPermissionRequiredMixin, DeleteView):
    permission_required = "website.delete_contact"
    model = Contact
    success_url = reverse_lazy("admin_panel:contact_list")

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        log_admin_action(
            request, action="delete", obj=self.object, description="پیام تماس حذف شد."
        )
        messages.success(request, "پیام با موفقیت حذف شد.")
        return super().post(request, *args, **kwargs)


class NewsletterListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "website.view_newsletter"
    model = Newsletter
    template_name = "admin_panel/website/newsletter_list.html"
    context_object_name = "subscribers"
    paginate_by = 50

    def get_queryset(self):
        qs = Newsletter.objects.all().order_by("email")
        search = self.request.GET.get("q", "").strip()
        if search:
            qs = qs.filter(email__icontains=search)
        return qs
