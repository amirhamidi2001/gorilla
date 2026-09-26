from admin_panel import services
from admin_panel.forms import PostForm
from admin_panel.mixins import AdminPermissionRequiredMixin
from admin_panel.services import log_admin_action
from blog.models import Comment, Post
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.views.generic import CreateView, DeleteView, ListView, UpdateView, View
from taggit.models import Tag


class PostListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "blog.view_post"
    model = Post
    template_name = "admin_panel/blog/post_list.html"
    context_object_name = "posts"
    paginate_by = 25

    def get_queryset(self):
        qs = (
            Post.objects.select_related("author")
            .prefetch_related("category")
            .annotate(comments_count=Count("comments"))
            .order_by("-created_at")
        )
        search = self.request.GET.get("q", "").strip()
        if search:
            qs = qs.filter(Q(title__icontains=search) | Q(content__icontains=search))

        status = self.request.GET.get("status")
        if status == "published":
            qs = qs.filter(status=True)
        elif status == "draft":
            qs = qs.filter(status=False)

        return qs

    def post(self, request, *args, **kwargs):
        """Bulk actions: publish / draft / delete."""
        if not request.user.has_perm("blog.publish_article"):
            raise PermissionDenied("شما اجازه انتشار مقاله را ندارید.")

        action = request.POST.get("bulk_action")
        ids = request.POST.getlist("selected")
        posts = Post.objects.filter(pk__in=ids)

        if action == "publish":
            for post in posts:
                services.set_post_status(request, post, True)
            messages.success(request, f"{posts.count()} مقاله منتشر شد.")
        elif action == "draft":
            for post in posts:
                services.set_post_status(request, post, False)
            messages.success(request, f"{posts.count()} مقاله به پیش‌نویس تبدیل شد.")
        elif action == "delete" and request.user.has_perm("blog.delete_post"):
            count = posts.count()
            for post in posts:
                log_admin_action(
                    request, action="delete", obj=post, description="مقاله حذف شد."
                )
            posts.delete()
            messages.success(request, f"{count} مقاله حذف شد.")

        return redirect("admin_panel:post_list")


class PostCreateView(AdminPermissionRequiredMixin, CreateView):
    permission_required = "blog.add_post"
    model = Post
    form_class = PostForm
    template_name = "admin_panel/blog/post_form.html"
    success_url = reverse_lazy("admin_panel:post_list")

    def form_valid(self, form):
        form.instance.author = self.request.user
        response = super().form_valid(form)
        log_admin_action(
            self.request,
            action="create",
            obj=self.object,
            description="مقاله جدید ایجاد شد.",
        )
        messages.success(self.request, "مقاله با موفقیت ایجاد شد.")
        return response


class PostUpdateView(AdminPermissionRequiredMixin, UpdateView):
    permission_required = "blog.change_post"
    model = Post
    form_class = PostForm
    template_name = "admin_panel/blog/post_form.html"
    success_url = reverse_lazy("admin_panel:post_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(
            self.request,
            action="update",
            obj=self.object,
            description="مقاله ویرایش شد.",
        )
        messages.success(self.request, "مقاله با موفقیت به‌روزرسانی شد.")
        return response


class PostDeleteView(AdminPermissionRequiredMixin, DeleteView):
    permission_required = "blog.delete_post"
    model = Post
    success_url = reverse_lazy("admin_panel:post_list")

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        log_admin_action(
            request, action="delete", obj=self.object, description="مقاله حذف شد."
        )
        messages.success(request, "مقاله با موفقیت حذف شد.")
        return super().post(request, *args, **kwargs)


class TagListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "blog.view_post"
    template_name = "admin_panel/blog/tag_list.html"
    context_object_name = "tags"
    paginate_by = 50

    def get_queryset(self):
        return Tag.objects.annotate(
            usage_count=Count("taggit_taggeditem_items")
        ).order_by("name")


class CommentListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "blog.view_comment"
    model = Comment
    template_name = "admin_panel/blog/comment_list.html"
    context_object_name = "comments"
    paginate_by = 30

    def get_queryset(self):
        qs = Comment.objects.select_related("post", "user").order_by("-created_at")
        status = self.request.GET.get("status")
        if status == "pending":
            qs = qs.filter(approved=False)
        elif status == "approved":
            qs = qs.filter(approved=True)
        return qs

    def post(self, request, *args, **kwargs):
        action = request.POST.get("bulk_action")
        ids = request.POST.getlist("selected")
        comments = Comment.objects.filter(pk__in=ids)

        if action == "approve":
            for comment in comments:
                services.set_comment_approved(request, comment, True)
            messages.success(request, f"{comments.count()} نظر تأیید شد.")
        elif action == "reject":
            for comment in comments:
                services.set_comment_approved(request, comment, False)
            messages.success(request, f"{comments.count()} نظر رد شد.")
        elif action == "delete" and request.user.has_perm("blog.delete_comment"):
            count = comments.count()
            for comment in comments:
                log_admin_action(
                    request, action="delete", obj=comment, description="نظر حذف شد."
                )
            comments.delete()
            messages.success(request, f"{count} نظر حذف شد.")

        return redirect("admin_panel:comment_list")
