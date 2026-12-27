import re


MAX_COMPONENT = 65535
NUMBER = r"(?:0|[1-9][0-9]{0,4})"


def numeric_version(value, lengths):
    if not isinstance(value, str) or not re.fullmatch(rf"{NUMBER}(?:\.{NUMBER})+", value):
        raise ValueError("Version must contain canonical numeric components")
    components = tuple(int(part) for part in value.split("."))
    if len(components) not in lengths or any(part > MAX_COMPONENT for part in components):
        raise ValueError("Invalid numeric version length or component range (0..65535)")
    if len(components) == 4 and components[-1] == 0:
        raise ValueError("Rock 5B revision must be positive")
    return components


def official_version(value):
    components = numeric_version(value, (2, 3))
    return components + (0,) * (3 - len(components))


def parse_revision(value):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("Rock 5B revision must be an integer in 1..65535")
    if not re.fullmatch(r"[1-9][0-9]{0,4}", str(value)) or not 1 <= int(value) <= MAX_COMPONENT:
        raise ValueError("Rock 5B revision must be an integer in 1..65535")
    return int(value)


def distribution_version(upstream_ref, revision):
    components = (*official_version(upstream_ref), parse_revision(revision))
    return ".".join(str(part) for part in components)


def release_tag(upstream_ref, revision):
    official_version(upstream_ref)
    return f"rock5b-{upstream_ref}-r{parse_revision(revision)}"


def validate_minimum_version(minimum, target):
    source = numeric_version(minimum, (2, 3, 4))
    destination = numeric_version(target, (4,))
    if source + (0,) * (4 - len(source)) > destination:
        raise ValueError("Minimum version must not exceed the target version")
    return minimum
