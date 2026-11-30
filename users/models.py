# users/models.py
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    external_id = models.CharField(max_length=255, blank=True, db_index=True)
    department = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "users_user"