"""Restricted YAML reader shared by all readiness stacks, so the manifest is
interpreted identically by A, B, B+ and HAPI (methodological requirement).
Deliberately small -- and therefore it REFUSES what it cannot represent instead
of returning something plausible: a silent misparse is a false state inside the
detector's own input. Supported: top-level `key: value`; one-level sections
(`key:` then indented `sub: value`); flow mappings `{k: v, ...}` whose values are
scalars or flat lists `[a, b]`. Every scalar is a string; matching surrounding
quotes are removed. Typed or nested data belongs in a JSON file the package
references (e.g. a golden file)."""

class YamlMiniError(ValueError): pass

def _sc(s):
    """Strip a comment: '#' at line start or after whitespace, outside quotes."""
    q = None
    for i, ch in enumerate(s):
        if q:
            if ch == q: q = None
        elif ch in "\"'": q = ch
        elif ch == "#" and (i == 0 or s[i - 1] in " \t"): return s[:i]
    return s

def _split(s, where):
    parts, cur, d, q = [], "", 0, None
    for ch in s:
        if q:
            cur += ch
            if ch == q: q = None
            continue
        if ch in "\"'": q = ch; cur += ch; continue
        if ch in "[{": d += 1
        elif ch in "]}": d -= 1
        if d < 0: raise YamlMiniError("%s: unbalanced brackets" % where)
        if ch == "," and d == 0: parts.append(cur); cur = ""
        else: cur += ch
    if d != 0 or q: raise YamlMiniError("%s: unbalanced brackets or quotes" % where)
    if cur.strip(): parts.append(cur)
    return parts

def _scalar(v, where):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'": return v[1:-1]
    if v[:1] in "\"'" or v[-1:] in "\"'": raise YamlMiniError("%s: unbalanced quote in %r" % (where, v[:40]))
    if v[:1] and v[:1] in "{[&*!|>%@`":
        raise YamlMiniError("%s: unsupported construct %r" % (where, v[:40]))
    return v

def _list(v, where):
    inner = v[1:-1]
    if not v.endswith("]") or "[" in inner or "{" in inner:
        raise YamlMiniError("%s: only flat lists [a, b] are supported" % where)
    return [_scalar(x, where) for x in _split(inner, where) if x.strip()]

def _flow(s, where="?"):
    s = s.strip()
    if not (s.startswith("{") and s.endswith("}")):
        raise YamlMiniError("%s: malformed flow mapping %r" % (where, s[:40]))
    o = {}
    for p in _split(s[1:-1], where):
        if ":" not in p: raise YamlMiniError("%s: flow entry without ':' %r" % (where, p.strip()[:40]))
        k, v = p.split(":", 1); k, v = k.strip(), v.strip()
        if k in o: raise YamlMiniError("%s: duplicate key %r" % (where, k))
        if v.startswith("{"):
            raise YamlMiniError("%s: nested mapping under %r -- put typed/nested data in a JSON file" % (where, k))
        o[k] = _list(v, where) if v.startswith("[") else _scalar(v, where)
    return o

def _value(v, where):
    if v.startswith("{"): return _flow(v, where)
    if v.startswith("["): return _list(v, where)
    return _scalar(v, where)

def yload(path):
    top, cur, sub_ind = {}, None, None
    for no, raw in enumerate(open(path), 1):
        where = "%s:%d" % (path, no)
        ln = _sc(raw.rstrip("\n")).rstrip()
        if not ln.strip(): continue
        lead = ln[:len(ln) - len(ln.lstrip())]
        if "\t" in lead: raise YamlMiniError("%s: tab indentation" % where)
        ind = len(lead); ln = ln.strip()
        if ln.startswith("- ") or ln == "-":
            raise YamlMiniError("%s: block lists are not supported -- use [a, b]" % where)
        if ":" not in ln: raise YamlMiniError("%s: line without ':' %r" % (where, ln[:40]))
        k, v = ln.split(":", 1); k, v = k.strip(), v.strip()
        if ind == 0:
            if k in top: raise YamlMiniError("%s: duplicate key %r" % (where, k))
            if v == "": top[k] = {}; cur = k; sub_ind = None
            else: top[k] = _value(v, where); cur = None
        else:
            if cur is None: raise YamlMiniError("%s: indented line outside a section" % where)
            if sub_ind is None: sub_ind = ind
            if ind != sub_ind: raise YamlMiniError("%s: nesting deeper than one level is not supported" % where)
            if v == "": raise YamlMiniError("%s: nested section %r -- one level only" % (where, k))
            if k in top[cur]: raise YamlMiniError("%s: duplicate key %r" % (where, k))
            top[cur][k] = _value(v, where)
    return top

def roles_of(man, root, os_path):
    cache = {}
    def get(spec):
        n, v = spec.split("@")
        if spec not in cache:
            cache[spec] = yload(os_path.join(root, "roles", n, v, "role.yaml"))
        return cache[spec]
    return get
