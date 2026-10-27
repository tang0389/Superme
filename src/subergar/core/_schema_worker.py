"""One bounded schema job. Stdio carries private JSON input and a fixed status."""

import json
import resource
import sys

MAX_BYTES = 40 * 1024 * 1024


def check_schema(schema):
    from jsonschema.validators import validator_for
    from referencing import Resource
    from referencing.jsonschema import DRAFT202012

    def dialect(value, inherited):
        if isinstance(value, dict) and "$schema" in value:
            selected = validator_for(value, default=None)
            if selected is None:
                raise ValueError()
            return selected
        return inherited

    validator = dialect(schema, validator_for({}))
    validator.check_schema(schema)
    # Resource knows each dialect's actual subschema positions. It does not
    # turn property names, const/enum values or annotation data into schemas.
    root = Resource.from_contents(schema, default_specification=DRAFT202012)
    pending = [(root, validator)]
    while pending:
        resource, inherited = pending.pop()
        contents = resource.contents
        if isinstance(contents, bool):
            continue
        current = dialect(contents, inherited)
        for keyword in ("$ref", "$dynamicRef", "$recursiveRef"):
            if keyword in current.VALIDATORS and keyword in contents:
                reference = contents[keyword]
                if not isinstance(reference, str) or not reference.startswith("#"):
                    raise ValueError()
        pending.extend((child, current) for child in resource.subresources())


def main():
    # Python regex may hold the GIL. This process can be killed independently
    # of the hub, with a kernel CPU limit in addition to its parent's wall clock.
    resource.setrlimit(resource.RLIMIT_CPU, (1, 1))
    payload = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        return "invalid"
    job = json.loads(payload)
    if job["operation"] == "check":
        for schema in job["schemas"]:
            check_schema(schema)
    elif job["operation"] == "validate":
        from jsonschema.validators import validator_for
        from referencing import Registry

        schema = job["schema"]
        check_schema(schema)
        validator_for(schema)(schema, registry=Registry()).validate(job["value"])
    else:
        return "invalid"
    return "valid"


if __name__ == "__main__":
    try:
        result = main()
    except Exception:
        result = "invalid"
    sys.stdout.write(result)
