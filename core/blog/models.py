from django.contrib.auth import get_user_model
from django.db import models
from django.urls import reverse
from taggit.managers import TaggableManager

User = get_user_model()


class Category(models.Model):
    """
    Represents a category to which blog posts can be assigned.
    """

    name = models.CharField(max_length=100)

    class Meta:
        verbose_name_plural = "Categories"
        # verbose_name = "Categorie"

    def __str__(self):
        """Returns the string representation of the category name."""
        return self.name


class Post(models.Model):
    """
    Represents a blog post with metadata, categorization, and tagging.
    """

    title = models.CharField(max_length=200)
    author = models.ForeignKey(User, on_delete=models.CASCADE)
    status = models.BooleanField(default=0)
    content = models.TextField()
    image = models.ImageField(
        upload_to="blog/", default="blog/default.webp", null=True, blank=True
    )
    video = models.FileField(
        upload_to="blog/videos/",
        null=True,
        blank=True,
        help_text="فرمت‌های مجاز: mp4, mkv, avi",
    )
    category = models.ManyToManyField(Category)
    tags = TaggableManager()
    counted_views = models.IntegerField(default=0)
    login_require = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-created_at"]
        permissions = [
            ("publish_article", "می‌تواند مقاله را منتشر کند"),
        ]

    def __str__(self):
        """Returns the string representation of the post title."""
        return self.title

    def get_absolute_url(self):
        return reverse("blog:post-detail", kwargs={"pk": self.pk})


class Comment(models.Model):
    """
    Represents a comment made by a user on a blog post.
    """

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="comments")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=100)
    email = models.EmailField()
    website = models.URLField(blank=True, null=True)
    comment = models.TextField()
    approved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        permissions = [
            ("approve_comment", "می‌تواند نظرات را تأیید یا رد کند"),
        ]

    def __str__(self):
        """Returns a readable string representation of the comment."""
        return f"Comment by {self.name} on {self.post.title}"
