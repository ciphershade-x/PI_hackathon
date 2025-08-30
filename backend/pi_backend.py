import os
import sys
import json
from datetime import datetime
from django.conf import settings
import django
from django.db import models, connection
from django.apps import apps, AppConfig
from django.http import JsonResponse, HttpResponse, HttpResponseBadRequest, HttpResponseNotAllowed, HttpResponseForbidden
from django.urls import path, re_path
from django.views.decorators.csrf import csrf_exempt
from django.shortcuts import get_object_or_404
from django.core.management import execute_from_command_line

# /c:/Users/Ciphershade x/Documents/PI_hackathon/backend/pi_backend.py
# Standalone minimal Django-based backend for a "PI library" (books + purchases).
# Run: python pi_backend.py runserver 8000
# This creates an SQLite DB file "pi_library.db" in the same folder.


# --- minimal Django setup ---

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "pi_library.db")

if not settings.configured:
    settings.configure(
        DEBUG=True,
        SECRET_KEY="pi-library-secret-key",
        ROOT_URLCONF=__name__,
        ALLOWED_HOSTS=["*"],
        INSTALLED_APPS=[
            "django.contrib.contenttypes",  # lightweight required app
            "pi_app",  # our pseudo-app (models below use app_label='pi_app')
        ],
        DATABASES={
            "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": DB_PATH}
        },
        MIDDLEWARE=[],
        TIME_ZONE="UTC",
        USE_TZ=True,
    )


django.setup()

# --- models (inline, using app_label to avoid package layout) ---


class PiAppConfig(AppConfig):
    name = "pi_app"
    verbose_name = "PI Library App"


apps.app_configs["pi_app"] = PiAppConfig("pi_app", sys.modules[__name__])
apps.apps_ready = True
apps.clear_cache()

class UserAccount(models.Model):
    username = models.CharField(max_length=150, unique=True)
    email = models.EmailField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "pi_app"

    def to_dict(self):
        return {"id": self.id, "username": self.username, "email": self.email, "created_at": self.created_at.isoformat()}


class Book(models.Model):
    title = models.CharField(max_length=255)
    author = models.CharField(max_length=200)
    price = models.DecimalField(max_digits=8, decimal_places=2, default=0.00)
    content = models.TextField(blank=True)  # book text
    available = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "pi_app"

    def to_dict(self, short=True):
        d = {"id": self.id, "title": self.title, "author": self.author, "price": float(self.price), "available": self.available}
        if not short:
            d["content"] = self.content
            d["created_at"] = self.created_at.isoformat()
        return d


class Purchase(models.Model):
    user = models.ForeignKey(UserAccount, on_delete=models.CASCADE)
    book = models.ForeignKey(Book, on_delete=models.CASCADE)
    purchased_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "pi_app"
        unique_together = ("user", "book")

    def to_dict(self):
        return {"id": self.id, "user_id": self.user_id, "book_id": self.book_id, "purchased_at": self.purchased_at.isoformat()}


# --- Create tables if missing (no migrations) ---
def ensure_tables():
    with connection.cursor() as cursor:
        existing = connection.introspection.table_names()
    models_to_create = [UserAccount, Book, Purchase]
    with connection.schema_editor() as schema_editor:
        for m in models_to_create:
            if m._meta.db_table not in existing:
                schema_editor.create_model(m)


ensure_tables()

# --- simple JSON helpers ---


def parse_json_request(request):
    try:
        if request.body:
            return json.loads(request.body.decode("utf-8"))
        return {}
    except Exception:
        return None


# --- Views ---


def ok(data):
    return JsonResponse(data, safe=False)


def list_books(request):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    qs = Book.objects.all().order_by("id")
    data = [b.to_dict() for b in qs]
    return ok({"books": data})


@csrf_exempt
def create_book(request):
    # Simple admin-style create endpoint (POST JSON)
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    payload = parse_json_request(request)
    if payload is None:
        return HttpResponseBadRequest("Invalid JSON")
    title = payload.get("title")
    author = payload.get("author", "")
    price = payload.get("price", 0.0)
    content = payload.get("content", "")
    if not title:
        return HttpResponseBadRequest("Missing title")
    b = Book.objects.create(title=title, author=author, price=price, content=content, available=True)
    return ok(b.to_dict(short=False))


def get_book(request, book_id):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    b = get_object_or_404(Book, pk=book_id)
    return ok(b.to_dict(short=False))


@csrf_exempt
def purchase_book(request, book_id):
    # POST JSON: {"username": "...", "email": "..."}
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    payload = parse_json_request(request)
    if payload is None:
        return HttpResponseBadRequest("Invalid JSON")
    username = payload.get("username")
    email = payload.get("email")
    if not username:
        return HttpResponseBadRequest("Missing username")
    book = get_object_or_404(Book, pk=book_id)
    if not book.available:
        return HttpResponseForbidden("Book not available for purchase")
    user, created = UserAccount.objects.get_or_create(username=username, defaults={"email": email})
    # check existing purchase
    if Purchase.objects.filter(user=user, book=book).exists():
        return ok({"status": "already_purchased", "user": user.to_dict(), "book": book.to_dict()})
    purchase = Purchase.objects.create(user=user, book=book)
    return ok({"status": "purchased", "purchase": purchase.to_dict(), "user": user.to_dict(), "book": book.to_dict()})


def get_user(request, user_id):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    user = get_object_or_404(UserAccount, pk=user_id)
    purchases = Purchase.objects.filter(user=user).select_related("book")
    books = [p.book.to_dict() for p in purchases]
    return ok({"user": user.to_dict(), "purchased_books": books})


def read_book(request, book_id):
    # GET with query param ?username=... or ?user_id=...
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    username = request.GET.get("username")
    user_id = request.GET.get("user_id")
    if not username and not user_id:
        return HttpResponseBadRequest("Provide username or user_id to read a purchased book")
    book = get_object_or_404(Book, pk=book_id)
    if username:
        try:
            user = UserAccount.objects.get(username=username)
        except UserAccount.DoesNotExist:
            return HttpResponseForbidden("User not found or hasn't purchased the book")
    else:
        user = get_object_or_404(UserAccount, pk=user_id)
    if not Purchase.objects.filter(user=user, book=book).exists():
        return HttpResponseForbidden("Book not purchased by this user")
    # Return content
    return ok({"book": book.to_dict(short=True), "content": book.content})


# Basic health endpoint
def health(request):
    return ok({"status": "ok", "time": datetime.utcnow().isoformat()})


# --- URL patterns ---
urlpatterns = [
    path("", health),
    path("books/", list_books),
    path("books/create/", create_book),
    re_path(r"^books/(?P<book_id>\d+)/$", get_book),
    re_path(r"^books/(?P<book_id>\d+)/purchase/$", purchase_book),
    re_path(r"^books/(?P<book_id>\d+)/read/$", read_book),
    re_path(r"^users/(?P<user_id>\d+)/$", get_user),
]


# --- simple bootstrapping: seed minimal data if empty ---
def seed_sample():
    if Book.objects.count() == 0:
        Book.objects.create(title="Sample Book: Python for Pi", author="PI Library", price=0.00, content="This is a sample book. Read anytime.", available=True)
        Book.objects.create(title="Django Essentials", author="Framework Team", price=5.99, content="Django content here.", available=True)


seed_sample()

# --- runserver entrypoint ---
if __name__ == "__main__":
    # Allow running management commands e.g. "runserver 8000"

    execute_from_command_line(sys.argv)