# RPCU branding: templates in rpcu/ (same volume) take precedence over Horizon's.
# Snippets run inside settings.py, possibly twice (projected-volume symlinks).
SITE_BRANDING = "RPCU OpenStack"
_rpcu_templates = os.path.join(ROOT_PATH, "local", "local_settings.d", "rpcu")
if _rpcu_templates not in TEMPLATES[0]["DIRS"]:
    TEMPLATES[0]["DIRS"].insert(0, _rpcu_templates)
