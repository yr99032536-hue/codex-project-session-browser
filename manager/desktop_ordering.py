from collections import defaultdict


DEFAULT_SECTIONS = {"threads", "projects", "chats", "agents", "orbit"}
MAX_SAFE_NUMBER = 2**53 - 1


def _array(container, key):
    if not isinstance(container, dict) or not isinstance(container.get(key), list):
        raise ValueError(f"Missing or invalid {key} metadata")
    return container[key]


def _identifier(value, label):
    if not isinstance(value, str) or not value:
        raise ValueError(f"Invalid {label} identity")
    return value


def _protected_threads(sidebar):
    pinned = _array(sidebar, "pinnedThreads")
    sections = _array(sidebar, "sections")
    hosts = sidebar.get("unavailableHosts", [])
    sources = sidebar.get("unavailableSources", [])
    if not isinstance(hosts, list) or not isinstance(sources, list):
        raise ValueError("Invalid app availability metadata")
    if any(host == "local" or isinstance(host, dict) and host.get("hostId") == "local" for host in hosts) or sources:
        raise ValueError("App metadata sources are unavailable")
    protected = set()
    for row in pinned:
        if not isinstance(row, dict):
            raise ValueError("Invalid pinned task metadata")
        protected.add(_identifier(row.get("id"), "pinned task"))
    section_ids = set()
    for section in sections:
        if not isinstance(section, dict):
            raise ValueError("Invalid sidebar section metadata")
        identifier = _identifier(section.get("sectionId"), "sidebar section")
        if identifier in section_ids:
            raise ValueError("Duplicate sidebar section identity")
        section_ids.add(identifier)
        items = _array(section, "itemKeys")
        for item in items:
            if not isinstance(item, str):
                raise ValueError("Invalid sidebar item metadata")
            if identifier not in DEFAULT_SECTIONS and item.startswith(("codex:thread:", "chatgpt:conversation:")):
                protected.add(item.rsplit(":", 1)[-1])
    return protected


def plan_project_orders(snapshot, listing, sidebar):
    protected = _protected_threads(sidebar)
    if not isinstance(snapshot, dict) or snapshot.get("version") != 1:
        raise ValueError("Unsupported numbering snapshot")
    entries = _array(snapshot, "entries")
    if snapshot.get("nativeCount") != len(entries):
        raise ValueError("Incomplete native numbering snapshot")
    current = {}
    for row in _array(listing, "threads") + _array(listing, "pinnedThreads"):
        if not isinstance(row, dict):
            raise ValueError("Invalid native task metadata")
        identifier = _identifier(row.get("id"), "native task")
        if identifier in current:
            raise ValueError("Duplicate native task identity")
        current[identifier] = row
    protected.update(row["id"] for row in listing["pinnedThreads"])
    groups = defaultdict(list)
    identities = set()
    numbers = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid numbering entry")
        identifier = _identifier(entry.get("threadId"), "numbering task")
        project = _identifier(entry.get("projectId"), "numbering project")
        number = entry.get("number")
        if identifier in identities:
            raise ValueError("Duplicate numbering task identity")
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= MAX_SAFE_NUMBER:
            raise ValueError("Invalid conversation number")
        if (project, number) in numbers:
            raise ValueError("Duplicate project conversation number")
        identities.add(identifier)
        numbers.add((project, number))
        row = current.get(identifier)
        if (identifier in protected or entry.get("origin") not in {"codex", "shared"}
                or row is None or row.get("kind") != "codex" or row.get("hostId") != "local"
                or row.get("archived") is True or row.get("projectId") != project
                or not isinstance(entry.get("cwd"), str) or not entry["cwd"]
                or row.get("cwd") != entry["cwd"]):
            continue
        groups[project].append((number, identifier))
    return {project: [identifier for _, identifier in sorted(members)]
            for project, members in sorted(groups.items()) if len(members) >= 2}


def _identifiers(values, label):
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"Invalid {label} task order")
    result = [_identifier(value, label) for value in values]
    if len(set(result)) != len(result):
        raise ValueError(f"Duplicate {label} task identity")
    return result


def relative_moves(desired, current=None):
    desired = _identifiers(desired, "desired")
    if current is not None:
        current = _identifiers(current, "current")
        included = set(desired)
        if [identifier for identifier in current if identifier in included] == desired:
            return []
    return [(desired[index], desired[index + 1]) for index in range(len(desired) - 2, -1, -1)]
