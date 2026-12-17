"""CTF app configuration."""

from django.apps import AppConfig


class CtfConfig(AppConfig):
    """Configuration for CTF app.

    ``config.apps.PortalConfig.ready()`` binds the CTF signal receivers and
    ports through ``ctf.services.startup.register_ctf_runtime()``.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "ctf"
    verbose_name = "CTF Management"
