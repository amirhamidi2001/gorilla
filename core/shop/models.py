from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils.text import slugify
from imagekit.models import ImageSpecField
from imagekit.processors import ResizeToFit

from core.fields import WebPImageField

User = get_user_model()


class Brand(models.Model):
    """
    Brand model to represent product manufacturers or labels.
    """

    name = models.CharField(max_length=255, unique=True)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    logo = WebPImageField(upload_to="brands/", blank=True, null=True)
    description = models.TextField(blank=True)
    website = models.URLField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["slug"]),
            models.Index(fields=["name"]),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("brand_detail", args=[self.slug])


class Category(models.Model):
    """
    Category model for organizing products.
    Supports slug URLs and optional parent category for hierarchy.
    """

    name = models.CharField(max_length=255, unique=True)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    description = models.TextField(blank=True)
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        related_name="subcategories",
        blank=True,
        null=True,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["slug"]),
            models.Index(fields=["name"]),
        ]
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("category_detail", args=[self.slug])

    @property
    def full_path(self):
        """Return full category hierarchy name."""
        names = [self.name]
        parent = self.parent
        while parent:
            names.append(parent.name)
            parent = parent.parent
        return " > ".join(reversed(names))


class Product(models.Model):
    """
    Product model for eCommerce application.
    Stores details such as name, description, price, stock,
    category, brand, and product images.
    """

    name = models.CharField(max_length=255, unique=True)
    slug = models.SlugField(max_length=255, unique=True, blank=True)

    category = models.ForeignKey(
        "Category", on_delete=models.CASCADE, related_name="products"
    )
    brand = models.ForeignKey(
        "Brand",
        on_delete=models.SET_NULL,
        related_name="products",
        blank=True,
        null=True,
    )

    description = models.TextField(blank=True)
    breif_description = models.TextField(null=True, blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=0)
    discount = models.DecimalField(max_digits=5, decimal_places=0, default=0)

    especial = models.BooleanField(default=False, null=True, blank=True)
    weight = models.IntegerField(default=0)
    taste = models.CharField(max_length=255, null=True, blank=True)
    stock = models.PositiveIntegerField(default=0)
    rating = models.DecimalField(
        max_digits=2,
        decimal_places=0,
        default=0,
        validators=[
            MinValueValidator(0),
            MaxValueValidator(5),
        ],
    )
    image = WebPImageField(
        upload_to="products/",
        default="products/default.webp",
        blank=True,
        null=True,
    )
    hologram = WebPImageField(
        upload_to="holograms/",
        default="holograms/hologram.webp",
        blank=True,
        null=True,
    )
    # Down-scaled copies generated on first use (no DB column / migration), so
    # pages never ship a multi-megapixel upload to a ~100-300px card. Templates
    # use `srcset` / `hologram_srcset` and let the browser pick the right width.
    t120 = ImageSpecField(
        source="image",
        processors=[ResizeToFit(120)],
        format="WEBP",
        options={"quality": 80},
    )
    t180 = ImageSpecField(
        source="image",
        processors=[ResizeToFit(180)],
        format="WEBP",
        options={"quality": 80},
    )
    t240 = ImageSpecField(
        source="image",
        processors=[ResizeToFit(240)],
        format="WEBP",
        options={"quality": 80},
    )
    t360 = ImageSpecField(
        source="image",
        processors=[ResizeToFit(360)],
        format="WEBP",
        options={"quality": 80},
    )
    thumb = ImageSpecField(
        source="image",
        processors=[ResizeToFit(480)],
        format="WEBP",
        options={"quality": 82},
    )
    medium = ImageSpecField(
        source="image",
        processors=[ResizeToFit(800)],
        format="WEBP",
        options={"quality": 85},
    )
    h120 = ImageSpecField(
        source="hologram",
        processors=[ResizeToFit(120)],
        format="WEBP",
        options={"quality": 80},
    )
    h180 = ImageSpecField(
        source="hologram",
        processors=[ResizeToFit(180)],
        format="WEBP",
        options={"quality": 80},
    )
    h240 = ImageSpecField(
        source="hologram",
        processors=[ResizeToFit(240)],
        format="WEBP",
        options={"quality": 80},
    )
    h360 = ImageSpecField(
        source="hologram",
        processors=[ResizeToFit(360)],
        format="WEBP",
        options={"quality": 80},
    )

    @property
    def srcset(self):
        """`srcset` value for the main product image (120/240/360/480 px)."""
        if not self.image:
            return ""
        return ", ".join(
            f"{getattr(self, n).url} {w}w"
            for n, w in (
                ("t120", 120),
                ("t180", 180),
                ("t240", 240),
                ("t360", 360),
                ("thumb", 480),
            )
        )

    @property
    def hologram_srcset(self):
        """`srcset` value for the hologram image (120/240/360 px)."""
        if not self.hologram:
            return ""
        return ", ".join(
            f"{getattr(self, n).url} {w}w"
            for n, w in (("h120", 120), ("h180", 180), ("h240", 240), ("h360", 360))
        )

    @property
    def detail_srcset(self):
        """`srcset` for the large product-detail image (480/800 px)."""
        if not self.image:
            return ""
        return f"{self.thumb.url} 480w, {self.medium.url} 800w"

    especial = models.BooleanField(default=False)
    available = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["slug"]),
            models.Index(fields=["name"]),
        ]
        permissions = [
            ("manage_inventory", "می‌تواند موجودی محصولات را مدیریت کند"),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("shop:product-detail", args=[self.slug])

    @property
    def stock_status(self):
        """Return a stock status keyword used for admin indicators."""
        from django.conf import settings

        threshold = getattr(settings, "LOW_STOCK_THRESHOLD", 5)
        if self.stock <= 0:
            return "out_of_stock"
        if self.stock <= threshold:
            return "low_stock"
        return "in_stock"

    def get_price(self, include_tax=False, discount=None):
        """Returns the final price of the product."""
        final_price = Decimal(self.price)

        if discount is None:
            discount = self.discount

        if discount:
            final_price *= 1 - (Decimal(discount) / 100)

        return final_price.quantize(Decimal("0"))

    @property
    def discount_amount(self):
        return self.price - self.get_price()

    @property
    def in_stock(self):
        return self.stock > 0


class ProductImage(models.Model):
    """
    Stores additional images for a product.
    Each image belongs to one product.
    """

    product = models.ForeignKey(
        "Product", on_delete=models.CASCADE, related_name="images"
    )
    alt = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Alternative text for SEO and accessibility.",
    )
    # Previously a JPEG ProcessedImageField (800x800 fill, q90); same geometry, now WebP.
    image = WebPImageField(
        upload_to="products/gallery/",
        quality=90,
        fit=(800, 800),
    )
    thumb = ImageSpecField(
        source="image",
        processors=[ResizeToFit(240)],
        format="WEBP",
        options={"quality": 80},
    )

    def __str__(self):
        return f"Image for {self.product.name}" if self.product else "No Product"


class Review(models.Model):
    """
    Represents a reviews made by a user on a Shop product.
    """

    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="reviews"
    )
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=100)
    email = models.EmailField()
    website = models.URLField(blank=True, null=True)
    review = models.TextField()
    approved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        """Returns a readable string representation of the review."""
        return f"Review by {self.name} on {self.product.name}"


class Wishlist(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="wishlists")
    product = models.ForeignKey(
        "Product", on_delete=models.CASCADE, related_name="wishlisted_by"
    )

    class Meta:
        unique_together = ("user", "product")

    def __str__(self):
        return f"{self.user.email} - {self.product.name}"
