"""Sample module for parser fixtures."""

import os
from typing import List
from .models import User
from app.services import users as user_service

MAX_RETRIES = 3


def outer(value: int, *args, **kwargs) -> str:
    """Outer function."""

    def inner(flag=True):
        return flag

    return str(value)


class Repository:
    """Repository handler."""

    default_branch = "main"

    def __init__(self, name: str) -> None:
        self.name = name

    def find(self, query: str, limit: int = 10) -> List[User]:
        return []

    @property
    def label(self):
        return self.name
