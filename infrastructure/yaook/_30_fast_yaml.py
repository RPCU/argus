# Horizon parses ~940 default policy rules with yaml.safe_load once per WSGI worker, on
# the first signed-in page: 3.4s with the pure Python loader, 0.4s with libyaml.
import yaml

if hasattr(yaml, "CSafeLoader"):
    yaml.SafeLoader = yaml.CSafeLoader
