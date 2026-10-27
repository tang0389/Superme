"""One bounded schema job. Stdio carries private JSON input and a fixed status."""

import json
import resource
import sys

MAX_BYTES = 40 * 1024 * 1024


def check_schema(schema):
    from jsonschema.validators import validator_for

    def local_references(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"$ref", "$dynamicRef", "$recursiveRef"} and (not isinstance(item, str) or not item.startswith("#")):
                    raise ValueError()
                local_references(item)
        elif isinstance(value, list):
            for item in value:
                local_references(item)

    local_references(schema)
    validator_for(schema).check_schema(schema)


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
