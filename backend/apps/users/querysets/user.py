from django.contrib.auth.base_user import BaseUserManager
from django.db import models
from django.db.models import F, Q


class UserQuerySet(models.QuerySet):
    def active(self):
        """Deactivation is how users are deleted, so this is the set of existing accounts."""
        return self.filter(is_active=True)

    def for_tenant(self, tenant_id):
        # `tenant_id=None` would match every hotel-less account (chain admins, superusers)
        # instead of returning nothing, so an empty scope is spelled out explicitly.
        if not tenant_id:
            return self.none()
        return self.filter(tenant_id=tenant_id)

    def search(self, value, field=None):
        if not value:
            return self
        if field:
            return self.filter(**{f"{field}__icontains": value})
        return self.filter(Q(first_name__icontains=value) | Q(last_name__icontains=value) | Q(email__icontains=value))

    def sorted_by(self, fields):
        if not fields:
            return self
        query = self
        ordering = []
        for field in fields:
            name = field.removeprefix("-")
            # INFO: nulls_last() in asc or desc can't help, we need sort empty fields
            if name == "first_name":
                query = query.exclude(first_name="")
            ordering.append(F(name).desc() if field.startswith("-") else F(name).asc())
        return query.order_by(*ordering)

    def list(self, tenant_id, sort_by=None, search_field=None, search_value=None):
        return (
            self.select_related("tenant")
            .prefetch_related("roles", "dashboards")
            .active()
            .for_tenant(tenant_id)
            .sorted_by(sort_by)
            .search(search_value, field=search_field)
        )


class UsersManager(BaseUserManager.from_queryset(UserQuerySet)):  # ty: ignore[unsupported-base]
    """
    Custom user model manager that supports using email instead of username.
    """

    def get_by_natural_key(self, username):
        return self.active().get(**{self.model.USERNAME_FIELD: username})

    def create_user(self, email, password, **extra_fields):
        """
        Creates and saves a User with the given email and password
        """
        if not email:
            raise ValueError("Users must have an email address")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save()
        return user

    def create_superuser(self, email, password, **extra_fields):
        """
        Creates and saves a superuser with the given email and password
        """
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        return self.create_user(email, password, **extra_fields)
