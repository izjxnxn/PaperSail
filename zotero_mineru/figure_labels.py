"""Match source and translated vector figures without touching unrelated graphics."""
def _figure_text(form, pdf):
    """Collect drawing-order glyphs in BabelDOC's nested figures, tracking vertical labels."""
    from pypdf.generic import ContentStream
    normal, vertical = [], []
    rotated = False
    for args, op in ContentStream(form, pdf).operations:
        if op == b"BT":
            rotated = False
        elif op == b"Tm":
            rotated = args[0] == args[3] == 0 and args[1] != 0 and args[2] != 0
        elif op in (b"Tj", b"TJ"):
            for glyphs in (args[0] if op == b"TJ" else args):
                if isinstance(glyphs, (str, bytes)):
                    (vertical if rotated else normal).append(glyphs.original_bytes)
        elif op in (b"'", b'"'):
            return None, None
    return b"".join(normal), b"".join(vertical)


def _figure_pairs(page):
    """Match original and translated figure objects in side-by-side engine output."""
    def objects(form):
        resources = form.get("/Resources")
        entries = resources.get_object().get("/XObject") if resources else None
        return entries.get_object() if entries else {}

    sides = {}
    for ref in objects(page).values():
        wrapper = ref.get_object()
        matrix = wrapper.get("/Matrix")
        children = objects(wrapper)
        if not matrix or "/fullpage" not in children:
            continue
        if matrix[:4] == [1, 0, 0, 1] and matrix[5] == 0:
            body = objects(children["/fullpage"])
            if body:
                sides[matrix[4]] = body
    left, right = sides.get(0), sides.get(float(page.mediabox.width) / 2)
    if not left or not right:
        return
    for key in left.keys() & right.keys():
        a, b = left[key], right[key]
        if (a.get("/Subtype") != "/Form" or b.get("/Subtype") != "/Form"
                or a.get("/BBox") != b.get("/BBox") or a.get("/Matrix") != b.get("/Matrix")):
            continue
        first, second = objects(a), objects(b)
        if first and second and first.keys() == second.keys():
            yield left, right, key, first, second


def preserve_figure_labels(path, mono=None):
    """Reuse the original vector figure only when just its rotated labels disappeared."""
    from pypdf import PdfReader, PdfWriter
    pdf = PdfReader(path)
    fixes = set()
    for index, page in enumerate(pdf.pages):
        for left, right, key, a, b in _figure_pairs(page):
            horizontal, labels = _figure_text(right[key], pdf)
            if not labels or _figure_text(left[key], pdf) != (horizontal, b""):
                continue
            if all(a[k].get("/Subtype") == b[k].get("/Subtype") == "/Image"
                   and a[k].get_data() == b[k].get_data() for k in a):
                fixes.add((index, key))
    if fixes:
        # Incremental update leaves the original page streams, fonts and images intact.
        writer = PdfWriter(pdf, incremental=True)
        single = PdfWriter(PdfReader(mono), incremental=True) if mono else None
        updated = False
        for index in {idx for idx, _ in fixes}:
            for left, right, key, _, _ in _figure_pairs(writer.pages[index]):
                if (index, key) in fixes:
                    if single:
                        objects = single.pages[index]["/Resources"].get("/XObject")
                        objects = objects.get_object() if objects else {}
                        if (key in objects and objects[key].get("/BBox") == left[key].get("/BBox")
                                and objects[key].get("/Matrix") == left[key].get("/Matrix")
                                and objects[key].get_data() == left[key].get_data()):
                            objects[key] = right.raw_get(key).clone(single)
                            updated = True
                    left[key] = right.raw_get(key)
        if updated:
            temporary = mono.with_suffix(".labels.pdf")
            single.write(temporary)
            temporary.replace(mono)
        temporary = path.with_suffix(".labels.pdf")
        writer.write(temporary)
        temporary.replace(path)
    return len(fixes)
