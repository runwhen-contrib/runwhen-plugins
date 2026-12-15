"""Narrow kubectl reads: only the fields a task uses leave the cluster.

`kubectl get -o json` returns a whole object, and a workload's or pod's spec carries its container
`env` (and `last-applied-configuration` repeats it), so a recording of that call would hold env
values. A `-o jsonpath` template names exactly the fields wanted instead: one line per field, so
the raw output (what a fixture records) never contains an env entry. `Projection.parse` turns the
lines back into a document shaped like the object, so the pure functions read it unchanged.

Line format, one object after a `@` line: `s:<path>=<string>` (a string field), `j:<path>=<JSON>`
(an object, list, number or bool) and `c:<name>|<image>|<limits JSON>` (one container). A field
the object lacks is an empty value and is left out of the document.
"""

import json

from k8s_gpu_operator_health.errors import RwError
from k8s_gpu_operator_health.k8s import run_checked


class Projection:
    def __init__(self, strings=(), values=(), containers=None):
        self.strings = tuple(strings)
        self.values = tuple(values)
        self.containers = containers  # the jsonpath of the container list, or None

    def template(self, many):
        parts = ['{"@\\n"}']
        for path in self.strings:
            parts.append(f'{{"s:{path}="}}{{.{path}}}{{"\\n"}}')
        for path in self.values:
            parts.append(f'{{"j:{path}="}}{{.{path}}}{{"\\n"}}')
        if self.containers:
            parts.append(
                f'{{range .{self.containers}[*]}}{{"c:"}}{{.name}}{{"|"}}{{.image}}{{"|"}}'
                '{.resources.limits}{"\\n"}{end}'
            )
        body = "".join(parts)
        return "{range .items[*]}" + body + "{end}" if many else body

    def parse(self, text, many):
        """The document (one object, or {"items": [...]} when many) from the template's output."""
        objects, current = [], None
        for line in (text or "").split("\n"):
            if line == "@":
                current = {}
                objects.append(current)
            elif not line:
                continue
            elif current is None or line[:2] not in ("s:", "j:", "c:"):
                raise RwError("internal", "kubectl returned output that is not the projection asked")
            elif line[0] == "c":
                name, _, rest = line[2:].partition("|")
                image, _, limits = rest.partition("|")
                container = {"name": name, "image": image}
                if limits:
                    try:
                        container["resources"] = {"limits": json.loads(limits)}
                    except ValueError:
                        raise RwError("internal", "kubectl returned bad container limits") from None
                _containers(current, self.containers).append(container)
            else:
                path, _, raw = line[2:].partition("=")
                if raw == "":
                    continue
                value = raw
                if line[0] == "j":
                    try:
                        value = json.loads(raw)
                    except ValueError:
                        raise RwError("internal", f"kubectl returned a bad value for {path}") from None
                _set(current, path.split("."), value)
        if many:
            return {"items": objects}
        if len(objects) != 1:
            raise RwError("internal", "kubectl returned no object")
        return objects[0]


def _containers(doc, path):
    keys = path.split(".")
    for key in keys[:-1]:
        doc = doc.setdefault(key, {})
    return doc.setdefault(keys[-1], [])


def _set(doc, keys, value):
    for key in keys[:-1]:
        doc = doc.setdefault(key, {})
    doc[keys[-1]] = value


def kubectl_projected(ctx, projection, *args, many=False):
    """`kubectl <args> -o jsonpath=<projection>`, parsed. A failed call raises RwError with its D64
    code."""
    result = run_checked(ctx, ["kubectl", *args, "-o", f"jsonpath={projection.template(many)}"])
    return projection.parse(result.stdout, many)


# What the tasks read of the built-in kinds. No env, no annotations, no command line.
WORKLOAD = Projection(
    strings=("kind", "metadata.name", "metadata.namespace", "metadata.uid"),
    values=("metadata.labels", "metadata.ownerReferences", "spec.replicas", "spec.selector", "status"),
    containers="spec.template.spec.containers",
)
POD = Projection(
    strings=(
        "metadata.name",
        "metadata.namespace",
        "metadata.uid",
        "metadata.creationTimestamp",
        "metadata.deletionTimestamp",
        "spec.nodeName",
        "status.phase",
        "status.reason",
    ),
    values=(
        "metadata.labels",
        "metadata.ownerReferences",
        "status.conditions",
        "status.containerStatuses",
    ),
    containers="spec.containers",
)
NODE = Projection(
    strings=("metadata.name",),
    values=(
        "metadata.labels",
        "spec.taints",
        "spec.unschedulable",
        "status.capacity",
        "status.allocatable",
        "status.conditions",
    ),
)
