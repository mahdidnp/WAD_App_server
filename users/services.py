
from django.contrib.auth import get_user_model
from django.db import transaction

from .models import Account


PUBLIC_ROLES = {
    Account.Role.CARETAKER,
    Account.Role.END_USER,
}


@transaction.atomic
def create_public_account(
    *,
    username,
    email,
    password,
    full_name,
    role,
):
    """
    Create a Django authentication user and its WAD Account.

    Only Caretaker and End User registration is permitted.
    """

    if role not in PUBLIC_ROLES:
        raise ValueError("Invalid registration role.")

    User = get_user_model()

    user = User.objects.create_user(
        username=username,
        email=email,
        password=password,
        is_staff=False,
        is_superuser=False,
    )

    account = Account.objects.create(
        user=user,
        role=role,
        full_name=full_name,
    )

    return account
