"""Verify S3 helpers fail closed when AWS_S3_BUCKET_NAME is unset (issue #779 burndown)."""

import pytest
from django.test import override_settings

from ctf import s3 as ctf_s3
from ctf.s3 import CTFFileError

pytestmark = pytest.mark.django_db


# (module, callable returning the result of invoking the function with dummy args)
CASES = [
    lambda: ctf_s3.delete_challenge_file("ctf/x"),
    lambda: ctf_s3.generate_download_url("ctf/x", "x.txt"),
]


@override_settings(AWS_S3_BUCKET_NAME="")
@pytest.mark.parametrize("invoke", CASES)
def test_raises_when_bucket_unset(invoke):
    with pytest.raises(CTFFileError):
        invoke()
