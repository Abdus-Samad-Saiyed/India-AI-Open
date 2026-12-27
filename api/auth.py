from datetime import timedelta
from uuid import UUID

import jwt
from django.conf import settings
from django.http import HttpRequest
from django.utils import timezone

from .models import User


def issue_token(user: User) -> str:
    """Sign a token for a login or an evaluator-provisioned account."""
    now = timezone.now()
    return jwt.encode(
        {
            "sub": str(user.pk), "role": user.role, "iss": "tomato",
            "iat": now, "exp": now + timedelta(hours=8),
        },
        settings.SECRET_KEY, algorithm="HS256",
    )


def token_user(request: HttpRequest) -> User | None:
    """Verify the bearer token and look up the account's current role and status."""
    parts = request.headers.get("Authorization", "").split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    try:
        claims = jwt.decode(
            parts[1], settings.SECRET_KEY, algorithms=["HS256"], issuer="tomato",
            options={"require": ["sub", "role", "iat", "exp", "iss"]},
        )
        user_id = UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        return None
    return User.objects.filter(pk=user_id, is_active=True, role=claims["role"]).first()
