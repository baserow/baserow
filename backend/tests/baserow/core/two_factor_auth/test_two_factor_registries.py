import hashlib
from urllib.parse import parse_qs, urlparse

import pyotp
import pytest
from freezegun import freeze_time

from baserow.core.two_factor_auth.exceptions import (
    TwoFactorAuthAlreadyConfigured,
    VerificationFailed,
)
from baserow.core.two_factor_auth.models import (
    TOTPAuthProviderModel,
    TOTPUsedCode,
    TwoFactorAuthRecoveryCode,
)
from baserow.core.two_factor_auth.registries import TOTPAuthProviderType
from baserow.test_utils.helpers import unreadable_secret

FULLWIDTH_DIGITS = str.maketrans("0123456789", "０１２３４５６７８９")


@pytest.mark.django_db
def test_totp_configure_already_configured(data_fixture):
    user = data_fixture.create_user()
    provider = data_fixture.configure_totp(user)

    with pytest.raises(TwoFactorAuthAlreadyConfigured):
        TOTPAuthProviderType().configure(user, provider)


@pytest.mark.django_db
def test_totp_configure_from_scratch(data_fixture):
    user = data_fixture.create_user()
    provider = data_fixture.configure_base_totp(user)

    provider = TOTPAuthProviderType().configure(user, provider=provider)

    # previous provider deleted
    assert TOTPAuthProviderModel.objects.filter(user=user).count() == 0
    assert provider.user == user
    assert provider.enabled is False
    assert provider.secret != ""
    assert provider.provisioning_url != ""
    assert provider.provisioning_qr_code.startswith("data:image/png;base64")

    # generate correct TOTP code based on provisioning_url
    provider.save()
    parsed_url = urlparse(provider.provisioning_url)
    params = parse_qs(parsed_url.query)
    secret = params.get("secret", [])[0]
    totp = pyotp.TOTP(secret)
    valid_code = totp.now()

    assert TOTPAuthProviderType().verify(code=valid_code, email=user.email)


@pytest.mark.django_db
def test_totp_configure_finish_configuration(data_fixture):
    user = data_fixture.create_user()
    provider = data_fixture.configure_base_totp(user)
    totp = pyotp.TOTP(provider.secret)
    code = totp.now()

    provider = TOTPAuthProviderType().configure(user, provider, code=code)

    assert provider.user == user
    assert provider.enabled is True
    assert provider.provisioning_url == ""
    assert provider.provisioning_qr_code == ""
    assert TOTPAuthProviderModel.objects.filter(user=user).count() == 1
    assert TwoFactorAuthRecoveryCode.objects.filter(user=user).count() == 8
    assert TOTPUsedCode.objects.filter(user=user).count() == 1


@pytest.mark.django_db
def test_totp_configure_finish_configuration_failed(data_fixture):
    user = data_fixture.create_user()
    provider = data_fixture.configure_base_totp(user)

    with pytest.raises(VerificationFailed):
        TOTPAuthProviderType().configure(user, provider, code="1234567")


@pytest.mark.django_db
def test_totp_configure_finish_configuration_secret_expired(data_fixture):
    with freeze_time("2020-02-01 00:00"):
        user = data_fixture.create_user()
        provider = data_fixture.configure_base_totp(user)
        totp = pyotp.TOTP(provider.secret)
        code = totp.now()

    with freeze_time("2020-02-01 00:31"):
        with pytest.raises(VerificationFailed):
            TOTPAuthProviderType().configure(user, provider, code=code)
            assert TOTPAuthProviderModel.objects.filter(user=user).count() == 0


@pytest.mark.django_db
def test_store_backup_codes(data_fixture):
    user = data_fixture.create_user()
    provider = data_fixture.configure_base_totp(user)
    assert TwoFactorAuthRecoveryCode.objects.filter(user=user).count() == 0

    TOTPAuthProviderType().store_backup_codes(provider, ["test1", "test2"])

    assert TwoFactorAuthRecoveryCode.objects.filter(user=user).count() == 2
    assert TwoFactorAuthRecoveryCode.objects.filter(
        user=user, code=hashlib.sha256("test1".encode("utf-8")).hexdigest()
    ).exists()
    assert TwoFactorAuthRecoveryCode.objects.filter(
        user=user, code=hashlib.sha256("test2".encode("utf-8")).hexdigest()
    ).exists()


@pytest.mark.django_db
def test_generate_backup_codes():
    codes = TOTPAuthProviderType().generate_backup_codes()
    assert len(codes) == 8
    for code in codes:
        assert len(code) == 11
        assert "0" not in code
        assert "o" not in code
        assert "i" not in code
        assert "1" not in code


@pytest.mark.django_db
def test_verify_with_code(data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00"):
        provider = data_fixture.configure_totp(user)
        assert TOTPUsedCode.objects.filter(user=user).count() == 1

    totp = pyotp.TOTP(provider.secret)

    with freeze_time("2020-02-01 00:05"):
        code = totp.now()
        assert TOTPAuthProviderType().verify(email=user.email, code=code)
        assert TOTPUsedCode.objects.filter(user=user).count() == 1


@pytest.mark.django_db
def test_verify_with_code_fails_wrong_code(data_fixture):
    user = data_fixture.create_user()
    data_fixture.configure_totp(user)

    with pytest.raises(VerificationFailed):
        TOTPAuthProviderType().verify(email=user.email, code="1234567")


@pytest.mark.django_db
def test_verify_with_code_code_cannot_be_reused(data_fixture):
    user = data_fixture.create_user()
    user_2 = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00"):
        provider = data_fixture.configure_totp(user)
        provider_2 = data_fixture.configure_totp(user_2)
        provider_2.secret = provider.secret
        provider_2.save()
    totp = pyotp.TOTP(provider.secret)

    with freeze_time("2020-02-01 00:05"):
        code = totp.now()

        # first time the code is valid
        assert TOTPAuthProviderType().verify(email=user.email, code=code)

        with pytest.raises(VerificationFailed):
            TOTPAuthProviderType().verify(email=user.email, code=code)

        # another user with the same secret would not be
        # affected
        assert TOTPAuthProviderType().verify(email=user_2.email, code=code)

    with freeze_time("2020-02-01 00:10"):
        code = totp.now()

        # user can use a new code from a different time window
        assert TOTPAuthProviderType().verify(email=user.email, code=code)

        # older used codes are automatically deleted upon successful
        # verification
        assert TOTPUsedCode.objects.filter(user=user).count() == 1


@pytest.mark.django_db
def test_verify_accepts_code_from_previous_time_step(data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00"):
        provider = data_fixture.configure_totp(user)
    totp = pyotp.TOTP(provider.secret)

    with freeze_time("2020-02-01 00:05:29"):
        code = totp.now()

    with freeze_time("2020-02-01 00:05:44"):
        assert TOTPAuthProviderType().verify(email=user.email, code=code)


@pytest.mark.django_db
def test_verify_rejects_previous_code_after_clock_tolerance(data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00"):
        provider = data_fixture.configure_totp(user)
    totp = pyotp.TOTP(provider.secret)

    with freeze_time("2020-02-01 00:05:29"):
        code = totp.now()

    with freeze_time("2020-02-01 00:05:46"):
        with pytest.raises(VerificationFailed):
            TOTPAuthProviderType().verify(email=user.email, code=code)


@pytest.mark.django_db
def test_verify_accepts_code_from_next_time_step(data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00"):
        provider = data_fixture.configure_totp(user)
    totp = pyotp.TOTP(provider.secret)

    with freeze_time("2020-02-01 00:05:31"):
        code = totp.now()

    with freeze_time("2020-02-01 00:05:16"):
        assert TOTPAuthProviderType().verify(email=user.email, code=code)


@pytest.mark.django_db
def test_verify_rejects_next_code_before_clock_tolerance(data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00"):
        provider = data_fixture.configure_totp(user)
    totp = pyotp.TOTP(provider.secret)

    with freeze_time("2020-02-01 00:05:31"):
        code = totp.now()

    with freeze_time("2020-02-01 00:05:14"):
        with pytest.raises(VerificationFailed):
            TOTPAuthProviderType().verify(email=user.email, code=code)


@pytest.mark.django_db
def test_verify_rejects_code_two_time_steps_old(data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00"):
        provider = data_fixture.configure_totp(user)
    totp = pyotp.TOTP(provider.secret)

    with freeze_time("2020-02-01 00:05:29"):
        code = totp.now()

    with freeze_time("2020-02-01 00:06:01"):
        with pytest.raises(VerificationFailed):
            TOTPAuthProviderType().verify(email=user.email, code=code)


@pytest.mark.django_db
def test_verify_rejects_replay_while_code_is_still_accepted(data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00"):
        provider = data_fixture.configure_totp(user)
    totp = pyotp.TOTP(provider.secret)

    with freeze_time("2020-02-01 00:05:00"):
        previous_code = totp.now()

    with freeze_time("2020-02-01 00:04:45"):
        assert TOTPAuthProviderType().verify(email=user.email, code=previous_code)

    with freeze_time("2020-02-01 00:05:44"):
        assert TOTPAuthProviderType().verify(email=user.email, code=totp.now())
        with pytest.raises(VerificationFailed):
            TOTPAuthProviderType().verify(email=user.email, code=previous_code)


@pytest.mark.django_db
@pytest.mark.parametrize("replayed_at", ["2020-02-01 00:05:10", "2020-02-01 00:05:40"])
def test_verify_rejects_replay_of_used_code_in_other_digit_characters(
    data_fixture, replayed_at
):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00"):
        provider = data_fixture.configure_totp(user)
    totp = pyotp.TOTP(provider.secret)

    with freeze_time("2020-02-01 00:05:00"):
        code = totp.now()
        assert TOTPAuthProviderType().verify(email=user.email, code=code)

    with freeze_time(replayed_at):
        with pytest.raises(VerificationFailed):
            TOTPAuthProviderType().verify(
                email=user.email, code=code.translate(FULLWIDTH_DIGITS)
            )


@pytest.mark.django_db
def test_verify_rejects_setup_code_replayed_in_other_digit_characters(data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00:00"):
        provider = data_fixture.configure_base_totp(user)
        code = pyotp.TOTP(provider.secret).now()
        TOTPAuthProviderType().configure(
            user, provider, code=code.translate(FULLWIDTH_DIGITS)
        )

    with freeze_time("2020-02-01 00:00:10"):
        with pytest.raises(VerificationFailed):
            TOTPAuthProviderType().verify(email=user.email, code=code)


@pytest.mark.django_db
def test_totp_configure_accepts_code_from_previous_time_step(data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2020-02-01 00:00:29"):
        provider = data_fixture.configure_base_totp(user)
        code = pyotp.TOTP(provider.secret).now()

    with freeze_time("2020-02-01 00:00:44"):
        provider = TOTPAuthProviderType().configure(user, provider, code=code)

    assert provider.enabled is True


@pytest.mark.django_db
def test_verify_with_backup_code(data_fixture):
    user = data_fixture.create_user()
    provider = data_fixture.configure_totp(user)
    backup_code = provider.backup_codes[0]

    assert TOTPAuthProviderType().verify(email=user.email, backup_code=backup_code)
    assert TwoFactorAuthRecoveryCode.objects.filter(user=user).count() == 7


@pytest.mark.django_db
@pytest.mark.parametrize("secret", ["", unreadable_secret()])
def test_an_unusable_secret_accepts_no_code_but_recovery_codes_still_work(
    data_fixture, secret
):
    provider_type = TOTPAuthProviderType()
    user = data_fixture.create_user()
    provider = data_fixture.configure_base_totp(user)
    provider.secret = secret
    provider.save()
    code_of_an_empty_secret = pyotp.TOTP("").now()

    with pytest.raises(VerificationFailed):
        provider_type.configure(user, provider, code=code_of_an_empty_secret)
    provider.enabled = True
    provider.save()
    with pytest.raises(VerificationFailed):
        provider_type.verify(code=code_of_an_empty_secret, email=user.email)

    provider_type.store_backup_codes(provider, ["test1"])
    assert provider_type.verify(backup_code="test1", email=user.email)


@pytest.mark.django_db
def test_verify_with_backup_code_fails(data_fixture):
    user = data_fixture.create_user()
    data_fixture.configure_totp(user)

    with pytest.raises(VerificationFailed):
        TOTPAuthProviderType().verify(email=user.email, backup_code="invalid")


@pytest.mark.django_db
def test_verify_no_provider(data_fixture):
    user = data_fixture.create_user()

    with pytest.raises(VerificationFailed):
        TOTPAuthProviderType().verify(email=user.email)


@pytest.mark.django_db
def test_totp_disable(data_fixture):
    user = data_fixture.create_user()
    user_2 = data_fixture.create_user()
    provider = data_fixture.configure_totp(user)
    data_fixture.configure_totp(user_2)
    assert TOTPUsedCode.objects.count() == 2

    TOTPAuthProviderType().disable(provider, user)

    assert TOTPAuthProviderModel.objects.filter(user=user).count() == 0
    assert TwoFactorAuthRecoveryCode.objects.filter(user=user).count() == 0
    assert TOTPUsedCode.objects.count() == 1
    assert TOTPUsedCode.objects.filter(user=user_2).count() == 1
