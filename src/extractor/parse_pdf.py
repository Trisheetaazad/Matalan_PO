# src/extractor/parse_pdf.py
import re
import ast
import pdfplumber
from dateutil import parser as dateparser
from ..utils.logger import get_logger

logger = get_logger(__name__)

RE_HEADER = {
    "supplier": re.compile(r"SUPPLIER:\s*([0-9\-]+)"),
    "date_printed": re.compile(r"Printed Date:\s*([0-9/:\sAPM]+)"),
    "order_date": re.compile(r"DATE:\s*([0-9A-Za-z\-\./]+)"),
    "order_type": re.compile(r"ORDER TYPE:\s*([A-Za-z]+)"),
    "season": re.compile(r"SEASON:\s*([A-Za-z0-9]+)"),
    "division": re.compile(r"DIVISION:\s*([A-Za-z]+)"),
    # DEPT may contain multiple words and can be followed by linecodes (B12345 / M12345),
    # other headers or a newline. Capture lazily up to a likely terminator so values
    # like 'BOYSWEAR FASHION' are returned, not a trailing linecode.
    "dept": re.compile(r"DEPT:\s*(.+?)(?=\s+(?:[A-Z]\d{4,8}|900\d+)\b|\n|BUYER:|AGENT:|COO:|ORDER NUMBER|SEASON:|DIVISION:|PORT:|PAYMENT TERMS:|BUYING TERMS:|$)", re.IGNORECASE),
    "buyer": re.compile(r"BUYER:\s*([A-Za-z ]+?)(?=\s+B\d+)"),
    "agent": re.compile(r"AGENT:\s*(\d+)"),
    "currency": re.compile(r"Currency:\s*(\w+)"),
    "style_description": re.compile(r"Style Description\s*:\s*(.+)"),
    "order_number": re.compile(r"ORDER NUMBER\s*:\s*([A-Z0-9, ]+)"),
    "linecodes": re.compile(r"LINECODE\(S\)\s*([A-Z0-9 \/]+)"),
    "port": re.compile(r"Port:([A-Za-z0-9 ]+)"),
    "coo": re.compile(r"COO:\s*([A-Za-z]+)"),
    "buying_terms": re.compile(r"Buying Terms:([A-Za-z0-9 ]+)"),
    "payment_terms": re.compile(r"Payment Terms:([A-Za-z0-9 \/]+)"),
    "shipping_method": re.compile(r"Shipping Method:([A-Za-z0-9 ]+)"),
}

# Add Supp Style Ref regex
RE_SUPP_STYLE_REF = re.compile(r"\b[A-Z]{3}\d{2}[A-Z]{3}\d{2}\b")
RE_13_BAR = re.compile(r"\b(\d{13})\b")
RE_LINECODE = re.compile(r"\b(B\d{4,8})\b", re.IGNORECASE)
RE_PACK_ID = re.compile(r"\b(B\d{4,7})\b", re.IGNORECASE)
RE_9000 = re.compile(r"\b(900\d+)\b")
# broaden linecode detection to capture other vendor-specific codes like M289143
# but avoid matching 9000... pack ids (those start with '9'). This regex will
# capture tokens like 'B371746' and 'M289143'. We'll use it for discovery and
# ordering while keeping the original RE_LINECODE for places that explicitly
# expect B-prefixed codes.
RE_LINECODE_ANY = re.compile(r"\b([A-Z]\d{4,8})\b", re.IGNORECASE)
# RE_AGE_IN_LINE kept for reference; no current callers rely on it.
# RE_AGE_IN_LINE = re.compile(r"Age\s*(\d+)\s*Years", re.IGNORECASE)
RE_DELIVERY = re.compile(
    r"(?P<linecode>B\d+).*?Age\s*(?P<size>\d+)\s*Years.*?(?P<units_in_outer>\d+)[\s,]+(?P<no_of_outers>\d+)[\s,]+(?P<total_units>\d+)",
    re.IGNORECASE
)

# Regex used to find multiple size-like tokens on a single line (Age, ranges, fractions, 'half' phrasing)
SIZE_MULTI_RE = re.compile(
    r"(Age\s*\d+(?:\s*(?:-|to|–)\s*\d+)?\s*Years?)|"
    r"(\b\d+(?:\.\d+)?\s*(?:-|–|to)\s*\d+(?:\.\d+)?\s*years?\b)|"
    r"(\b\d+\s*(?:\d+/\d+|[¼½¾])\s*years?\b)|"
    r"(\b\d+\s*to\s*\d+(?:\s*(?:\d+/\d+|[¼½¾]|half))?\s*years?\b)|"
    r"(\b\d+\s*half\s*year(?:s)?\s*(?:to\s*\d+)?\b)",
    re.IGNORECASE
)

# standalone size words often appear without 'Age' or 'Years'
SIZE_WORD_RE = re.compile(r"\b(Extra[\s-]*Large|XXL|XL|Small|Medium|Large)\b", re.IGNORECASE)


def extract_size_token_from_line(line):
    """Extract a raw size token from a text line.

    This tries to capture 'Age X Years', hyphen ranges like '2 - 3 years',
    and looser tokens such as '1 to 1 half years' by taking a small window
    before the word 'year(s)'. The returned string is raw and should be
    normalized later by `normalize_size`.
    """
    if not line:
        return ""
    # Try ordered specific patterns to avoid greedy capture of preceding text
    patterns = [
        # Age X - Y Years or Age X to Y Years
        r"age\s*\d+(?:\s*(?:-|to|–)\s*\d+)?\s*years?",
        # Numeric range like '2 - 3 years' or '2-3 years'
        r"\b\d+(?:\.\d+)?\s*(?:-|–|to)\s*\d+(?:\.\d+)?\s*years?\b",
        # Mixed fractions like '1 1/2 years' or '1½ years'
        r"\b\d+\s*(?:\d+\/\d+|[¼½¾])\s*years?\b",
        # Forms like '1 to 1 half years' or '1 to 1 1/2 years'
        r"\b\d+\s*to\s*\d+(?:\s*(?:\d+\/\d+|[¼½¾]|half))?\s*years?\b",
        # Forms like '1 half year to 2' or '1 half year to 2 years'
        r"\b\d+\s*half\s*year(?:s)?\s*(?:to\s*\d+)?\b",
        # Simple '1 1/2 years' or '1 years'
        r"\b\d+(?:\.\d+)?\s*years?\b",
    ]

    for pat in patterns:
        m = re.search(pat, line, re.IGNORECASE)
        if m:
            return m.group(0).strip()

    # fallback: find 'year' and take a small local window (last resort)
    low = line.lower()
    idx = low.find('year')
    if idx != -1:
        start = max(0, idx - 20)
        token = line[start: idx + 6]
        return token.strip()
    return ""

# Default ratio column names: start empty and populate after scanning the document
RATIO_COLS = []
# convenience single-value names for older code; left unset until detection
RATIO_COL_A = None
RATIO_COL_B = None


def parse_pack_type_table(text):
    # return dict with instructions and carton sizes for ratio/singles
    instructions = {"ratio": "", "singles": "", "ratio_carton": "", "singles_carton": ""}

    # Try a more targeted extraction: look between CARTON AND PACKING INSTRUCTIONS and BOX - END LABELS
    start_m = re.search(r"CARTON\s+AND\s+PACKING\s+INSTRUCTIONS", text, re.IGNORECASE)
    if start_m:
        tail = text[start_m.end():]
        end_m = re.search(r"BOX\s*-\s*END\s+LABELS", tail, re.IGNORECASE)
        block = tail[:end_m.start()] if end_m else tail
    else:
        # fallback to previous behavior
        m = re.search(r"Pack\s+Type\s+Description\s+Carton\s+Size\s+Packing\s+Instruction.*?\n(.*?)(?:\n\n|\Z)", text, re.IGNORECASE | re.DOTALL)
        block = m.group(1) if m else ""

    if not block:
        return instructions

    # Capture RATIO Boxed <carton> <instruction up to '<num>S.' marker (e.g. '1S.' or '2S.')
    # Accept 'Boxed' or 'Boxed Hanging' and allow carton-size to be one or two tokens
    rm = re.search(r"RATIO\s+Boxed(?:\s+Hanging)?\s+(.*?\d+S\.)", block, re.IGNORECASE | re.DOTALL)
    if rm:
        rest = rm.group(1).strip()
        # split into tokens and determine carton-size heuristically
        toks = rest.split()
        carton = ""
        instr = rest
        if toks:
            # if first token contains '/' or has any digit, treat as carton (single token)
            if '/' in toks[0] or re.search(r"\d", toks[0]):
                # handle pure-digit + word combo (e.g. '10 Pack')
                if toks[0].isdigit() and len(toks) > 1:
                    carton = toks[0] + ' ' + toks[1]
                    instr = ' '.join(toks[2:])
                else:
                    carton = toks[0]
                    instr = ' '.join(toks[1:])
            else:
                # fallback: if first token is uppercase-ish but next contains digits, prefer first token
                carton = toks[0]
                instr = ' '.join(toks[1:])
        instr = instr.strip()
        instr = re.sub(r"\s+", " ", instr).strip()
        instructions['ratio'] = instr
        instructions['ratio_carton'] = carton

    # Capture SINGLES Boxed <carton> <instruction up to '<num>S.' marker
    sm = re.search(r"SINGLES\s+Boxed(?:\s+Hanging)?\s+(.*?\d+S\.)", block, re.IGNORECASE | re.DOTALL)
    if sm:
        rest = sm.group(1).strip()
        toks = rest.split()
        carton = ""
        instr = rest
        if toks:
            if '/' in toks[0] or re.search(r"\d", toks[0]):
                if toks[0].isdigit() and len(toks) > 1:
                    carton = toks[0] + ' ' + toks[1]
                    instr = ' '.join(toks[2:])
                else:
                    carton = toks[0]
                    instr = ' '.join(toks[1:])
            else:
                carton = toks[0]
                instr = ' '.join(toks[1:])
        instr = instr.strip()
        instr = re.sub(r"\s+", " ", instr).strip()
        instructions['singles'] = instr
        instructions['singles_carton'] = carton

    return instructions


def extract_text_from_pdf(pdf_path, table_settings=None):
    pages = []
    page_tables = []
    with pdfplumber.open(pdf_path) as pdf:
        for idx, p in enumerate(pdf.pages, start=1):
            pages.append(p.extract_text(x_tolerance=2) or "")
            tables = p.extract_tables(table_settings=table_settings) if table_settings else p.extract_tables()
            page_tables.append({"page": idx, "tables": tables or []})
    full = "\n".join(pages)
    logger.debug("Extracted %d chars from %s", len(full), pdf_path)
    return full, pages, page_tables


def parse_header(text):
    """Extract header-level fields from the full text and return a dict.

    This is a lightweight replacement to ensure downstream code has the
    minimal expected keys: supplier, order_date, order_numbers, supp_style_ref.
    """
    header = {}
    for k, r in RE_HEADER.items():
        try:
            m = r.search(text)
            if m:
                header[k] = m.group(1).strip()
        except Exception:
            # ignore bad regex matches
            continue

    # normalize order_date if present
    if header.get("order_date"):
        try:
            dt = dateparser.parse(header["order_date"], dayfirst=True)
            # Format as dd-MMM-yy (e.g., 02-Jul-24)
            header["order_date"] = dt.strftime("%d-%b-%y").replace('-', '-').title()
        except Exception:
            pass

    # supp style ref: try strict pattern first, then fallback to a token
    # following a colour token (e.g. 'BLACK GCW25TCJ1A').
    m_style = RE_SUPP_STYLE_REF.search(text)
    if m_style:
        header["supp_style_ref"] = m_style.group(0)
    else:
        m_col = re.search(r"\b(?:BLACK|WHITE|CHARCOAL|NAVY|BROWN|BEIGE|GREY|GRAY|RED|BLUE)\b\s+([A-Z0-9\-]{5,20})", text, re.IGNORECASE)
        header["supp_style_ref"] = m_col.group(1) if m_col else ""

    # Extract order numbers (letter-prefixed, e.g. B12345/M12345) from the text as a fallback
    # accept any token that starts with a letter followed by digits
    found = re.findall(r"\b[A-Z]\d+\b", text, re.IGNORECASE)
    seen = []
    for o in found:
        o_up = o.strip().upper()
        if o_up not in seen:
            seen.append(o_up)
    header["order_numbers"] = seen or [""]

    # Fallback buyer extraction: sometimes BUYER: is followed by country or other tokens
    # e.g. 'BUYER: Stef Pilkington United Kingdom Payment Terms:...'
    if not header.get("buyer"):
        m_b = re.search(r"BUYER:\s*(.+?)(?=\s+(?:United Kingdom|Payment Terms|Payment|Agent|COO|Factory|DIVISION|SEASON|Port|$))", text, re.IGNORECASE | re.DOTALL)
        if m_b:
            cand = m_b.group(1).strip()
            # prefer two or more capitalized words as the buyer name
            m_name = re.search(r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)", cand)
            if m_name:
                header["buyer"] = m_name.group(1).strip()
            else:
                # fallback: take up to first two tokens that look like a name
                parts = [p for p in re.split(r"\s+", cand) if p]
                if len(parts) >= 2:
                    header["buyer"] = f"{parts[0]} {parts[1]}"
                elif parts:
                    header["buyer"] = parts[0]
                else:
                    header["buyer"] = None

    # Normalize any captured buying_terms to a canonical Incoterm token if possible
    if header.get("buying_terms"):
        bt = str(header.get("buying_terms") or "")
        m_inc_local = re.search(r"\b(FOB|CIF|EXW|CFR|DDP|DAP|FCA)\b", bt, re.IGNORECASE)
        if m_inc_local:
            header["buying_terms"] = m_inc_local.group(1).upper()
        else:
            # if no canonical token was found in the captured group, clear it
            # so that the global fallback can attempt to detect it elsewhere
            header["buying_terms"] = ""

    # Fallback: if buying terms not captured by explicit header regex or not normalized,
    # try to detect common Incoterms-like tokens anywhere in the document.
    if not header.get("buying_terms"):
        m_inc = re.search(r"\b(FOB|CIF|EXW|CFR|DDP|DAP|FCA)\b", text, re.IGNORECASE)
        if m_inc:
            header["buying_terms"] = m_inc.group(1).upper()

    # --- Extract per-linecode Supp Style Ref mapping ---
    # Look for a block starting at 'SUPP STYLE REF' and ending at 'DEPT:' (if present)
    try:
        # Prefer to capture until the DEPT heading; keep end markers minimal so
        # we don't prematurely truncate the section when other headings like
        # SEASON/DIVISION appear inside the SUPP STYLE REF block.
        end_markers = [r"DEPT:", r"\bDEPT\b"]
        supp_block = _get_section_between(text, start_marker_patterns=[r"SUPP\s*STYLE\s*REF"], end_marker_patterns=end_markers)
    except Exception:
        supp_block = ""

    # initialize module-level mapping if missing
    global global_linecode_suppstyle_map
    if 'global_linecode_suppstyle_map' not in globals() or global_linecode_suppstyle_map is None:
        global_linecode_suppstyle_map = {}

    if supp_block:
        # For every linecode occurrence in the SUPP STYLE REF block attempt to
        # capture the supplier style ref token immediately before it. Prefer a
        # strict RE_SUPP_STYLE_REF match; otherwise take the nearest previous
        # non-colour token that looks like a style ref (contains letters and
        # digits and is of plausible length). This handles cases where multiple
        # linecodes are listed with their corresponding style refs on the same
        # line (e.g. 'CHARCOAL DDW24BSP02 B157682').
        for m in RE_LINECODE_ANY.finditer(supp_block):
            lc = m.group(1).upper()
            look_window_start = max(0, m.start() - 120)
            ctx = supp_block[look_window_start:m.start()]
            supp = None

            # 1) Prefer an explicit strict style ref pattern within the nearby context
            found = RE_SUPP_STYLE_REF.findall(ctx)
            if found:
                supp = found[-1]

            # 2) Otherwise, examine the tokens immediately before the linecode
            if not supp:
                # split on whitespace but keep punctuation attached so we can strip it
                toks = re.findall(r"\S+", ctx)
                # Walk backwards over tokens to find a plausible candidate
                colours = set(["BLACK","WHITE","CHARCOAL","NAVY","BROWN","BEIGE","GREY","GRAY","RED","BLUE"])
                for candidate in reversed(toks[-6:]):
                    cand = candidate.strip().strip(',:;()[]')
                    if not cand:
                        continue
                    cand_up = cand.upper()
                    # skip colour words and obvious headings
                    if cand_up in colours or cand_up in ("ORDER","TYPE","SEASON","DIVISION","DEPT","COO","PORT"):
                        continue
                    # token should include at least one letter and one digit for most style refs
                    if re.search(r"[A-Za-z]", cand) and re.search(r"\d", cand) and 2 <= len(cand) <= 40:
                        supp = cand
                        break

                # final fallback: if nothing plausible found, attempt a looser match
                if not supp and toks:
                    last = toks[-1].strip().strip(',:;()[]')
                    if last:
                        supp = last

            if supp:
                global_linecode_suppstyle_map[lc] = supp

    # --- Extract per-order Destination mapping ---
    # Look for a block between 'COMMERCIAL DETAILS' and 'MUST BE ON ALL PRODUCTS'
    # and collect any 'ORDER NUMBER: Bxxxx' and subsequent 'Destination:' tokens.
    try:
        order_destinations = {}
        comm_block = _get_section_between(text, start_marker_patterns=[r"COMMERCIAL DETAILS"], end_marker_patterns=[r"MUST BE ON ALL PRODUCTS"]) or ""
        current_order = None
        if comm_block:
            for ln in comm_block.splitlines():
                if not ln or not ln.strip():
                    continue
                line = ln.strip()
                # start a new order bucket when an ORDER NUMBER is found
                # order numbers start with a letter (B/M/...) followed by digits
                m_ord = re.search(r"ORDER\s+NUMBER\s*:\s*([A-Z]\d+)", line, re.IGNORECASE)
                if m_ord:
                    current_order = m_ord.group(1).strip().upper()
                    if current_order not in order_destinations:
                        order_destinations[current_order] = []
                    continue

                # only collect Destination tokens once we have an active order
                if not current_order:
                    continue

                # capture one or more 'Destination: <value>' occurrences on the line
                for m in re.finditer(r"Destination\s*:\s*([^:]+?)(?=(?:Destination\s*:|$))", line, re.IGNORECASE):
                    dest_raw = m.group(1).strip()
                    # split common separators (comma or slash) into multiple destinations
                    parts = re.split(r"[,/]+", dest_raw)
                    for p in parts:
                        val = p.strip()
                        if val and val not in order_destinations[current_order]:
                            order_destinations[current_order].append(val)
        if order_destinations:
            header['order_destinations'] = order_destinations
    except Exception:
        # non-fatal: do not block header parsing on failures here
        pass

    return header


def _get_section_between(text, start_marker_patterns, end_marker_patterns):
    """Return the substring between the first matching start pattern and the first
    matching end pattern after that start. Patterns are lists of regex strings.
    """
    start_re = re.compile("|".join(start_marker_patterns), re.IGNORECASE)
    end_re = re.compile("|".join(end_marker_patterns), re.IGNORECASE)
    m_start = start_re.search(text)
    if not m_start:
        return ""
    start_pos = m_start.end()
    m_end = end_re.search(text, pos=start_pos)
    end_pos = m_end.start() if m_end else len(text)
    return text[start_pos:end_pos]


def parse_box_end_labels(text, pages=None):
    results = []

    section = _get_section_between(
        text,
        start_marker_patterns=[r"\bEND\s+LABEL\b", r"\bend\s+label\b", r"\bBOX\s+END\s+LABELS?\b", r"\bBOX\s+END\s+LABEL\b"],
        end_marker_patterns=[r"\bINNER\s+PACK\s+LABELS\b", r"\bINNER\s+PACK\s+LABEL\b", r"\bINNER\s+PACKS?\b"]
    )

    if not section:
        fallback = re.search(r"PRODUCT\s+LABEL(?:ING)?\s+AND\s+PACKAGING\s+DETAILS(.*?)(?:\n\n|\Z)",
                             text, re.IGNORECASE | re.DOTALL)
        if fallback:
            section = fallback.group(1)

    if not section:
        section = text

    header = parse_header(text)
    nearby_orders = header.get("order_numbers", [""])

    # try to extract barcode mapping from any embedded list blocks first
    list_barcode_map = _extract_box_barcodes(section)

    lines = [l.strip() for l in section.splitlines() if l.strip()]

    seen_packids = set()
    dedupe_line_age = {}

    # Legacy filter kept here for context; current parsing does not use it.
    # exclude_words = set(["BOX", "AGE", "SIZE", "SKU", "DESCRIPTION", "LABEL", "PACK", "INNER", "UPPER", "LOWER", "EAN", "BARCODE", "RRP", "SELL", "PRICE", "QTY", "OF", "LABELS"])

    for ln in lines:
        # Require either an age/years token or pack/ratio/singles indicators to consider this line
        # broaden to consider vendor-specific linecodes like 'M289143' by using RE_LINECODE_ANY
        if not ("year" in ln.lower() or "age" in ln.lower() or re.search(r"\b(SINGLES|RATIO)\b", ln, re.IGNORECASE) or RE_LINECODE_ANY.search(ln) or RE_13_BAR.search(ln)):
            continue

        raw_line = ln

        pack_type = "UNKNOWN"
        if re.search(r"\bSINGLES\b", ln, re.IGNORECASE):
            pack_type = "SINGLES"
        elif re.search(r"\bRATIO\b", ln, re.IGNORECASE):
            pack_type = "RATIO"

        m_line = RE_LINECODE.search(ln)
        linecode = m_line.group(1) if m_line else ""

        # Prefer a 9000-style pack id if present; fall back to B-prefixed codes
        m_pack = RE_9000.search(ln)
        if not m_pack:
            m_pack = RE_PACK_ID.search(ln)
        packid = m_pack.group(1) if m_pack else ""

        # Extract a size token from the line. Prefer explicit 'Age ... Years' but
        # also accept patterns like '2 - 3 years', '1 to 1 half years',
        # '1 half year to 2' and other nearby 'years' substrings. Keep the
        # raw token here and let downstream normalize_size() canonicalize it.
        def _extract_size_token(line):
            # Prefer explicit 'Age ... Years' matches (including ranges)
            m_age_range = re.search(r"age\s*\d+(?:\s*(?:-|to|–)\s*\d+)?\s*years?", line, re.IGNORECASE)
            if m_age_range:
                return m_age_range.group(0).strip()
            # If 'years' occurs, take a reasonable window before the word to capture descriptors
            low = line.lower()
            idx = low.find('year')
            if idx != -1:
                start = max(0, idx - 40)
                token = line[start: idx + 6]
                return token.strip()
            return ""

        size = _extract_size_token(ln)

        upper_bar = ""
        lower_bar = ""
        
        # For ratio rows, no barcodes should be assigned
        if pack_type == "RATIO":
            upper_bar = ""
            lower_bar = ""
        else:
            # For singles rows, try to find matching barcodes from the map
            if packid:
                # First try to match using both pack_id and size for most specific match
                key = _create_barcode_key(packid, size)
                for k, v in list_barcode_map.items():
                    if isinstance(v, dict) and v.get("pack_id") == packid:
                        # If size matches exactly or size is empty (generic mapping), use it
                        if not v.get("size") or v.get("size") == size:
                            upper_bar = v.get("13_digit_upper_barcode", "")
                            lower_bar = v.get("13_digit_lower_barcode", "")
                            break
                            
            # If no barcode found from the map, don't assign any barcode
            # This removes special cases and relies entirely on the mapping


        rec = {
            "raw": raw_line,
            # "colour": colour,
            "linecode": linecode,
            "size": size,
            "pack_id": packid,
            "13_digit_upper_barcode": upper_bar,
            "13_digit_lower_barcode": lower_bar,
            "pack_type": pack_type,
            "nearby_order_numbers": nearby_orders
        }

        if rec["pack_id"] and rec["pack_id"] in seen_packids:
            logger.debug("Skipping duplicate pack_id %s for line: %s", rec["pack_id"], raw_line)
            continue

        key = (rec["linecode"], rec["size"])

        if key in dedupe_line_age:
            existing = dedupe_line_age[key]
            if not existing.get("linecode") and rec.get("linecode"):
                dedupe_line_age[key] = rec
                if rec["pack_id"]:
                    seen_packids.add(rec["pack_id"])
            else:
                ex_pack = existing.get("pack_type", "UNKNOWN")
                new_pack = rec.get("pack_type", "UNKNOWN")
                if ex_pack != new_pack:
                    if new_pack == "SINGLES" and ex_pack == "RATIO":
                        if existing.get("pack_id"):
                            seen_packids.discard(existing.get("pack_id"))
                        dedupe_line_age[key] = rec
                        if rec["pack_id"]:
                            seen_packids.add(rec["pack_id"])
                        
                    else:
                        logger.debug("Keeping existing record for %s (existing pack_type=%s, new=%s)", key, ex_pack, new_pack)
                        continue
                else:
                    logger.debug("Duplicate same pack_type for %s; skipping new line.", key)
                    continue
        else:
            dedupe_line_age[key] = rec
            if rec["pack_id"]:
                seen_packids.add(rec["pack_id"])

    for k, v in dedupe_line_age.items():
        results.append(v)

    return results


def _create_barcode_key(pack_id, size):
    """Create a unique key for barcode mapping using pack_id and size."""
    return f"{pack_id}_{size}" if pack_id and size else None

def _extract_box_barcodes(text):
    """Extract a mapping of pack_id -> {'13_digit_upper_barcode','13_digit_lower_barcode'}

    This looks for Python-style nested list literals inside the BOX - END LABELS
    section. When a table is found it will attempt to locate a header row
    (containing tokens like 'PACK ID', '13 DIGIT UPPER', '13 DIGIT LOWER') and
    use the header to detect which column indices contain the pack id and the
    upper/lower 13-digit barcodes. If headers are not found we fall back to the
    common indices (pack id index=2, upper=3, lower=5).
    """

    def _from_list_blocks(sec_text):
        mapping_local = {}

        # First, collect all parsed table literals with their span positions so we
        # can detect adjacent/complementary tables that need to be zipped horizontally.
        parsed_matches = []
        for lm in re.finditer(r"\[\s*\[.*?\]\s*\]", sec_text, re.DOTALL):
            literal = lm.group(0)
            try:
                parsed = ast.literal_eval(literal)
            except (ValueError, SyntaxError):
                continue
            if not isinstance(parsed, list) or not parsed:
                continue
            parsed_matches.append((lm.start(), lm.end(), parsed))

        # combine adjacent parsed tables if they are very close in the text and
        # have the same number of data rows — this often represents a table
        # that was split into two bracketed arrays by the PDF text extraction.
        combined_tables = []
        i = 0
        while i < len(parsed_matches):
            _, end_i, tbl_i = parsed_matches[i]
            # try to greedily combine with following tables while proximity is small
            combined = tbl_i
            j = i + 1
            while j < len(parsed_matches):
                start_j, end_j, tbl_j = parsed_matches[j]
                # if the gap between the end of i and start of j is small, consider combining
                if start_j - end_i <= 200:
                    # If both have header+rows and same data count, zip them
                    len_i = sum(1 for r in combined if isinstance(r, (list, tuple)))
                    len_j = sum(1 for r in tbl_j if isinstance(r, (list, tuple)))
                    # Heuristic: if both have >1 rows and the same number of rows, combine by zipping
                    if len_i > 0 and len_j > 0 and len_i == len_j:
                        # Build zipped rows: concatenate corresponding rows
                        new_tbl = []
                        for rowA, rowB in zip(combined, tbl_j):
                            if isinstance(rowA, (list, tuple)) and isinstance(rowB, (list, tuple)):
                                new_tbl.append(list(rowA) + list(rowB))
                            else:
                                # fallback: append as-is
                                new_tbl.append(rowA)
                        combined = new_tbl
                        end_i = end_j
                        j += 1
                        continue
                    else:
                        # Not combinable, break out
                        break
                else:
                    break
            combined_tables.append(combined)
            # advance i to j
            i = j

        # if no combined_tables found, fall back to individual parsed tables
        if not combined_tables and parsed_matches:
            combined_tables = [pm[2] for pm in parsed_matches]

        # process each combined table to extract pack id and barcodes
        for parsed in combined_tables:
            # find a header row within the first few rows
            header_idx = None
            header_row = None
            for i, r in enumerate(parsed[:6]):
                if not isinstance(r, (list, tuple)):
                    continue
                row_text = " ".join([str(c).upper() if c is not None else "" for c in r])
                if any(h in row_text for h in ("PACK ID", "13 DIGIT", "PACK QTY", "PACK", "8 CHAR")):
                    header_idx = i
                    header_row = [str(c).upper() if c is not None else "" for c in r]
                    break

            # If no explicit header found, attempt to treat the first row as header
            if header_row is None and isinstance(parsed[0], (list, tuple)):
                header_row = [str(c).upper() if c is not None else "" for c in parsed[0]]
                header_idx = 0

            # build reverse lookup for header terms
            def find_hdr_index(hdr_keywords):
                if not header_row:
                    return None
                for j, cell in enumerate(header_row):
                    for kw in hdr_keywords:
                        if kw in cell:
                            return j
                return None

            idx_packid = find_hdr_index(("PACK ID", "PACKID", "9000", "PACK ID"))
            idx_upper = find_hdr_index(("UPPER", "13 DIGIT UPPER", "13 DIGIT"))
            idx_lower = find_hdr_index(("LOWER", "13 DIGIT LOWER"))

            # fallbacks to common indices used in sample data
            if idx_packid is None:
                idx_packid = 2
            if idx_upper is None:
                idx_upper = 3
            if idx_lower is None:
                idx_lower = 5

            # iterate data rows starting after header_idx (if header exists)
            start_row = header_idx + 1 if header_idx is not None else 1
            for row in parsed[start_row:]:
                if not isinstance(row, (list, tuple)):
                    continue
                # ensure we have enough columns before trying to index
                if len(row) <= idx_packid:
                    continue
                try:
                    pid_raw = row[idx_packid]
                except Exception:
                    pid_raw = None
                if not pid_raw:
                    continue
                pid = str(pid_raw).strip()
                # normalise pack id to 9000... or B-prefixed codes if present
                m = re.search(r"(900\d+|B\d{0,9})", pid)
                if not m:
                    continue
                pid = m.group(1)

                # get upper and lower using indices, validate 13-digit
                upper = ""
                lower = ""
                if idx_upper is not None and idx_upper < len(row):
                    cell = row[idx_upper]
                    if cell is not None:
                        s = str(cell).strip()
                        m_u = RE_13_BAR.search(s)
                        if m_u:
                            upper = m_u.group(1)
                if idx_lower is not None and idx_lower < len(row):
                    cell = row[idx_lower]
                    if cell is not None:
                        s = str(cell).strip()
                        m_l = RE_13_BAR.search(s)
                        if m_l:
                            lower = m_l.group(1)

                # Build a searchable text of the row and extract size token
                row_text = " ".join([str(c) if c is not None else "" for c in row])
                size = extract_size_token_from_line(row_text)

                # If the row explicitly contains 'RATIO' skip mapping here
                if re.search(r"\bRATIO\b", row_text, re.IGNORECASE):
                    continue

                # If the row contains an explicit SINGLES pattern, prefer exact extraction
                m_singles = re.search(r"(\d{13})\s+SINGLES\s+(\d{13})", row_text, re.IGNORECASE)
                if m_singles:
                    upper = m_singles.group(1)
                    lower = m_singles.group(2)
                # otherwise keep values already found by index-based lookup

                if upper or lower:
                    mapping_local[pid] = {
                        "13_digit_upper_barcode": upper,
                        "13_digit_lower_barcode": lower,
                        "pack_id": pid,
                        "size": size
                    }

        # Second-pass heuristics: some parsed tables may not place the pack id and
        # barcodes in the expected header-led columns. For any parsed table rows
        # where a pack id is present but we didn't capture barcodes yet, try to
        # extract any 13-digit tokens from the same row and assign them.
        for parsed in combined_tables:
            # iterate every row and search for a pack id and 13-digit numbers
            for row in parsed:
                if not isinstance(row, (list, tuple)):
                    continue
                # collect all strings from the row
                row_text = " ".join([str(c) if c is not None else "" for c in row])
                # find pack id in the row
                m_pid = re.search(r"(900\d+|B\d{0,9})", row_text)
                if not m_pid:
                    continue
                pid = m_pid.group(1)
                if pid in mapping_local and mapping_local[pid].get("13_digit_upper_barcode"):
                    continue
                # If this row contains RATIO keyword, skip mapping here
                if re.search(r"\bRATIO\b", row_text, re.IGNORECASE):
                    continue

                # Prefer an explicit SINGLES pattern: upper (before SINGLES) and lower (after)
                m_singles = re.search(r"(\d{13})\s+SINGLES\s+(\d{13})", row_text, re.IGNORECASE)
                if m_singles:
                    upper = m_singles.group(1)
                    lower = m_singles.group(2)
                else:
                    bars = RE_13_BAR.findall(row_text)
                    upper = bars[0] if bars else ""
                    lower = bars[1] if len(bars) > 1 else ""

                # Extract size from the row text using helper
                size = extract_size_token_from_line(row_text)

                if upper or lower:
                    mapping_local[pid] = {
                        "13_digit_upper_barcode": upper,
                        "13_digit_lower_barcode": lower,
                        "pack_id": pid,
                        "size": size
                    }

        # Final fallback: search the original section lines for pack ids and
        # take the nearest 13-digit tokens on the same line. This will catch
        # cases where pdfplumber produced text lines instead of neat list blocks.
        # Only populate entries that are still missing.
        for m in re.finditer(r"\b(900\d+)\b", sec_text):
            pid = m.group(1)
            if pid in mapping_local and mapping_local[pid].get("13_digit_upper_barcode"):
                continue
            # get the full line containing this pack id
            line_start = sec_text.rfind('\n', 0, m.start())
            line_end = sec_text.find('\n', m.end())
            if line_start == -1:
                line_start = 0
            if line_end == -1:
                line_end = len(sec_text)
            line = sec_text[line_start:line_end]

            # If this line mentions RATIO explicitly, do not map barcodes for it
            if re.search(r"\bRATIO\b", line, re.IGNORECASE):
                continue

            # Prefer explicit SINGLES pattern
            m_singles = re.search(r"(\d{13})\s+SINGLES\s+(\d{13})", line, re.IGNORECASE)
            if m_singles:
                upper = m_singles.group(1)
                lower = m_singles.group(2)
            else:
                bars = RE_13_BAR.findall(line)
                upper = bars[0] if bars else ""
                lower = bars[1] if len(bars) > 1 else ""

            # Extract size from the line using helper
            size = extract_size_token_from_line(line)

            if upper or lower:
                mapping_local[pid] = {
                    "13_digit_upper_barcode": upper,
                    "13_digit_lower_barcode": lower,
                    "pack_id": pid,
                    "size": size
                }

        return mapping_local

    section = _get_section_between(
        text,
        start_marker_patterns=[r"BOX\s*-\s*END\s*LABELS?", r"END\s+LABEL"],
        end_marker_patterns=[r"INNER\s*PACK\s*LABELS?", r"INNER\s*PACKS?"],
    )
    if not section:
        return {}

    # Prefer tables found in the BOX - END LABELS section, but fall back to
    # scanning the whole document for bracketed list blocks if none found.
    mapping = _from_list_blocks(section)
    # Also collect mappings from the whole document and use them to fill any
    # missing pack ids or empty barcode fields found in the section-level mapping.
    mapping_all = _from_list_blocks(text)
    if mapping_all:
        for k, v in mapping_all.items():
            if k not in mapping:
                mapping[k] = v
            else:
                # fill empty upper/lower from global mapping when missing
                if not mapping[k].get("13_digit_upper_barcode") and v.get("13_digit_upper_barcode"):
                    mapping[k]["13_digit_upper_barcode"] = v.get("13_digit_upper_barcode")
                if not mapping[k].get("13_digit_lower_barcode") and v.get("13_digit_lower_barcode"):
                    mapping[k]["13_digit_lower_barcode"] = v.get("13_digit_lower_barcode")
    return mapping





def parse_delivery_entries(text):
    results = []
    for ln in text.splitlines():
        m = RE_DELIVERY.search(ln)
        if m:
            gd = m.groupdict()
            results.append({
                "linecode": gd.get("linecode","").strip(),
                "size": f"Age {gd.get('size')} Years" if gd.get("size") else "",
                "units_in_outer": gd.get("units_in_outer","").strip(),
                #"no_of_outers": gd.get("no_of_outers","").strip(),
                "total_units": gd.get("total_units","").strip(),
                "packid": "",
            })
        else:
            if "900" in ln and ("age" in ln.lower() or "year" in ln.lower()):
                m_line = RE_LINECODE.search(ln)
                m_9000 = RE_9000.search(ln)
                nums = re.findall(r"\b(\d{1,4})\b", ln)
                units = nums[-3:] if len(nums) >= 3 else []
                size = extract_size_token_from_line(ln)
                results.append({
                    "linecode": m_line.group(1) if m_line else "",
                    "size": size,
                    "units_in_outer": units[0] if units else "",
                    "total_units": units[2] if len(units)>2 else "",
                    "packid": m_9000.group(1) if m_9000 else ""
                })
    return results


def extract_all(pdf_path, table_settings=None):
    text, pages, page_tables = extract_text_from_pdf(pdf_path, table_settings=table_settings)
    header = parse_header(text)
    box_labels = parse_box_end_labels(text, pages=pages)
    delivery_entries = parse_delivery_entries(text)

    pack_instructions = parse_pack_type_table(text)

    m = re.search(
        r"(CARTON AND PACKING INSTRUCTIONS|DELIVERY AND PACKING INSTRUCTIONS|PACKING INSTRUCTION)(.*?)(?:\n\n|\Z)",
        text, re.IGNORECASE | re.DOTALL
    )
    general_instruction = m.group(2).strip() if m else ""

    return {
        "raw_text": text,
        "header": header,
        "box_labels": box_labels,
        "delivery_entries": delivery_entries,
        "packing_instructions": pack_instructions,
        "packing_instruction": general_instruction,
        "order_packings": parse_order_packings(text),
        "page_tables": page_tables
    }


def _find_order_blocks(text):
    """Return list of (order_number, block_text) for each ORDER NUMBER section.

    We look for sections that include the ORDER NUMBER line and go until the
    next occurrence of 'MATALAN Purchase Order Supplier Copy' or the next
    'ORDER NUMBER' or end of text.
    """
    blocks = []
    # Find all ORDER NUMBER sections followed by BUYT
    # look for order blocks where ORDER NUMBER starts with a letter (e.g. B, M)
    for m in re.finditer(r"ORDER NUMBER\s*:\s*([A-Z][A-Z0-9]+)\s*\nBUYT", text, re.IGNORECASE):
        order = m.group(1).strip()
        start = m.start()
        # Find end at next "MATALAN Purchase Order Supplier Copy" or next order
        m_end = re.search(r"MATALAN Purchase Order Supplier Copy|ORDER NUMBER\s*:", text[start+1:], re.IGNORECASE)
        end = start + 1 + m_end.start() if m_end else len(text)
        block_text = text[start:end].strip()

        # Try to extract any embedded Python-style 2D array/list blocks inside
        parsed_tables = []
        for lm in re.finditer(r"\[\s*\[.*?\]\s*\]", block_text, re.DOTALL):
            literal = lm.group(0)
            try:
                parsed = ast.literal_eval(literal)
                if isinstance(parsed, list):
                    parsed_tables.append(parsed)
            except (ValueError, SyntaxError):
                # ignore malformed literal
                logger.debug("Failed to literal_eval table block for order %s", order)

        blocks.append((order, block_text, parsed_tables))
        logger.debug("Found block for order %s (len=%d), parsed_tables=%d", order, len(block_text), len(parsed_tables))
    return blocks


def parse_order_packings(text):
    # Detect dynamic ratio column names from header-like lines if present
    def _detect_ratio_column_names(doc_text):
        """Scan the document (or block) for a header line containing two
        numeric column headings (e.g. '... LINECODE SIZE 90006 90007 TOTAL ...')
        and set the module-level RATIO_COL_A / RATIO_COL_B accordingly.
        """
        global RATIO_COL_A, RATIO_COL_B
        # look in the first 2000 chars for a header-like line
        snippet = doc_text[:4000]
        # find lines containing 'LINECODE' and any 9000-style pack id tokens
        for ln in snippet.splitlines():
            if 'LINECODE' in ln.upper():
                nums = re.findall(r"\b(900\d+)\b", ln)
                if len(nums) >= 1:
                    # keep unique order-preserving
                    uniq = list(dict.fromkeys(nums))
                    if uniq:
                        # set global list and create convenience aliases for as many
                        # columns as were found (RATIO_COL_A, RATIO_COL_B, RATIO_COL_C, ...)
                        global RATIO_COLS
                        RATIO_COLS = uniq
                        # create convenience uppercase letter aliases dynamically
                        for i, val in enumerate(RATIO_COLS):
                            alias = f"RATIO_COL_{chr(ord('A') + i)}"
                            globals()[alias] = val
                        # ensure at least A/B exist for older code compatibility
                        if len(RATIO_COLS) >= 1:
                            globals()['RATIO_COL_A'] = RATIO_COLS[0]
                        if len(RATIO_COLS) >= 2:
                            globals()['RATIO_COL_B'] = RATIO_COLS[1]
                        logger.debug(f"Detected dynamic ratio columns: {RATIO_COLS}")
                        return

    # Initialize tracking of ratio linecode to column mapping
    global global_linecode_map, global_linecode_order, RATIO_COLS, global_linecode_ratio_packid
    # these globals may be reset between PDFs by reset_parser_state(); if
    # not present, fall back to initial defaults
    if 'global_linecode_map' not in globals() or global_linecode_map is None:
        global_linecode_map = {}  # {linecode: "90006"}
    if 'global_linecode_order' not in globals() or global_linecode_order is None:
        global_linecode_order = []  # order of seen linecodes mapped to ratio cols
    # mapping from linecode -> detected 9000 pack id for ratio rows (best-effort)
    if 'global_linecode_ratio_packid' not in globals() or global_linecode_ratio_packid is None:
        global_linecode_ratio_packid = {}
    if 'RATIO_COLS' not in globals() or RATIO_COLS is None:
        RATIO_COLS = [RATIO_COL_A, RATIO_COL_B]

    # attempt detection (best-effort) before parsing blocks
    try:
        _detect_ratio_column_names(text)
    except Exception:
        # non-fatal - keep defaults
        pass

    def map_ratio_value(linecode, value):
        """Helper to map a ratio value to the correct column based on linecode order.

        Returns a tuple of (val_for_colA, val_for_colB) for backward compatibility
        with code that expects two return slots. Internally we support mapping to
        an arbitrary-length list of RATIO_COLS; values beyond the first two will
        be returned in the second slot if needed (best-effort).
        """
        global global_linecode_map, global_linecode_order, RATIO_COLS
        # initialize return slots
        val_a = ""
        val_b = ""

        if linecode in global_linecode_map:
            mapped = global_linecode_map[linecode]
            # place into a/b depending on mapped column index
            try:
                idx = RATIO_COLS.index(mapped)
            except Exception:
                idx = 0
            if idx == 0:
                val_a = value
            elif idx == 1:
                val_b = value
            else:
                # overflow - put into second slot (best-effort)
                val_b = value
        else:
            # assign next available ratio column based on seen order
            next_idx = len(global_linecode_order)
            assigned = RATIO_COLS[next_idx] if next_idx < len(RATIO_COLS) else RATIO_COLS[-1]
            global_linecode_map[linecode] = assigned
            global_linecode_order.append(linecode)
            try:
                idx = RATIO_COLS.index(assigned)
            except Exception:
                idx = 0
            if idx == 0:
                val_a = value
            elif idx == 1:
                val_b = value
            else:
                val_b = value
            logger.debug(f"Mapping linecode {linecode} -> {assigned}: {value}")

        return val_a, val_b

    # (globals already initialized above) continue

    result = {}  
    blocks = _find_order_blocks(text)
    for blk_item in blocks:
        # support both (order, blk) and (order, blk, parsed_tables)
        if len(blk_item) == 3:
            order, blk, parsed_tables = blk_item
        else:
            order, blk = blk_item
            parsed_tables = []

        # Also attempt per-block detection of ratio column names in case the
        # header row appears inside the order block rather than at the top of
        # the document. This is best-effort and non-fatal.
        try:
            _detect_ratio_column_names(blk)
        except Exception:
            pass

        order_data = {"pack_type": "UNKNOWN", "has_ratio": False, "has_singles": False, "rows": []}
        # Extract barcodes per block was previously used for debugging; no current logic consumes it.
        # pack_barcodes = _extract_box_barcodes(blk)

        # If parsed tables exist, prefer mapping from them
        mapped_rows = []
    
        # Process mapped rows if we have them
        all_rows = []  # collect all rows here and sort at end
        
        if mapped_rows:
            all_rows.extend(mapped_rows)
        else:
            # detect if the block contains RATIO and/or SINGLES sections
            has_ratio = bool(re.search(r"\bRATIO\b", blk, re.IGNORECASE))
            has_singles = bool(re.search(r"\bSINGLES\b", blk, re.IGNORECASE))
            
            cur_colour = ""
            cur_linecode = ""

        lines = [l.strip() for l in blk.splitlines() if l.strip()]

        # existing heuristics below (kept for backward compatibility)
        # detect if RATIO header exists (contains a 90000* token)
        # ratio_header_idx = None
        for i, ln in enumerate(lines[:10]):
            if re.search(r"\b900\d+\b", ln):
                # ratio_header_idx = i
                break

        # iterate lines and extract rows (existing logic preserved)
        for ln in lines:
            # skip the ORDER NUMBER line to avoid capturing the order as a linecode
            if re.search(r"ORDER\s+NUMBER", ln, re.IGNORECASE):
                continue
            # skip obvious header or summary lines
            if re.match(r"^(LINECODE|COLOUR|PACK TYPE|NO OF OUTERS|TOTAL|GRAND TOTAL|UNITS|PACK ID)", ln, re.IGNORECASE):
                continue

            # capture COLOR tokens
            m_color = re.match(r"^([A-Za-z]+(?:\s+[A-Za-z]+)*)\s+(B\d{5,7})\b", ln)
            if m_color:
                cur_colour = m_color.group(1).upper()

                # parts = ln.split()
                # if len(parts) == 1:
                #     cur_colour = m_color.group(1).upper()
                #     continue
                # else:
                    #cur_colour = m_color.group(1).upper()

            # find linecode if present: prefer explicit B-prefixed codes but accept other letter-digit tokens
            m_line = RE_LINECODE.search(ln)
            if m_line:
                cur_linecode = m_line.group(1)
            else:
                m_line_any = RE_LINECODE_ANY.search(ln)
                if m_line_any:
                    cur_linecode = m_line_any.group(1)

            # find pack id (9000x) if present. Prefer pattern where pack id precedes 'Age' (i.e. between pack id and size)
            m_9000 = re.search(r"\b(900\d+)\b(?=\s+Age)", ln)
            if not m_9000:
                m_9000 = RE_9000.search(ln)

            # find size token (Age/X years or loose 'years' tokens)
            size = extract_size_token_from_line(ln)

            # If no explicit 'Age' token found, try to pick up standalone size words
            # such as 'Small', 'Medium', 'Large', 'Extra Large', 'XXL' which often
            # appear on both left (ratio) and right (singles) fragments.
            if not size:
                # If there's a 9000 pack id, prefer a size token on the left of it
                if m_9000:
                    left_part = ln[: m_9000.start()]
                    m_sz = None
                    for mm in re.finditer(SIZE_WORD_RE, left_part):
                        m_sz = mm
                    if m_sz:
                        size = m_sz.group(1).strip()
                # otherwise, try to find the first size word in the whole line
                if not size:
                    m_sz2 = re.search(SIZE_WORD_RE, ln)
                    if m_sz2:
                        size = m_sz2.group(1).strip()

            # extract numbers on the line (used as fallback)
            nums = re.findall(r"\b(\d{1,6})\b", ln)

            # Special-case: lines that contain two size tokens (e.g. the
            # combined singles/ratio presentation). Example:
            # B100979 Age 2 - 3 Years 3 960 B100979 90007 Age 2 - 3 Years 45 25 1125 2085
            # In this layout: after the 1st 'Years' the first number is the
            # value that maps to the first 9000 (ratio) column and the next
            # number is the total units for that age. After the 2nd 'Years'
            # occurrence the sequence is units_in_inner, no_of_outers, total_units
            # for the singles row. We prefer to parse these explicitly.
            multi_matches = list(SIZE_MULTI_RE.finditer(ln))
            if len(multi_matches) >= 2:
                # Process the first size occurrence (ratio fragment)
                m1 = multi_matches[0]
                tail1 = ln[m1.end(): m1.end() + 120]
                nums1 = re.findall(r"\b(\d{1,6})\b", tail1)
                ratio_value = nums1[0] if len(nums1) >= 1 else ""
                total1 = nums1[1] if len(nums1) >= 2 else (nums[-1] if nums else "")

                # map ratio_value to any linecodes on this line; accept Mxxxx tokens as well
                lcs = [mm.group(1) for mm in re.finditer(RE_LINECODE_ANY, ln)]
                # Filter out any accidental captures that are 9000 packids or 13-digit bars
                filtered = []
                for t in lcs:
                    if RE_9000.match(str(t)):
                        continue
                    if RE_13_BAR.match(str(t)):
                        continue
                    filtered.append(t)
                lcs = filtered
                if not lcs and cur_linecode:
                    lcs = [cur_linecode]
                for lc in lcs:
                    va, vb = map_ratio_value(lc, ratio_value)
                    age_token = m1.group(0).strip()
                    # pick a plausible numeric age for sorting
                    m_age_guess = re.search(r"(\d+)", age_token)
                    age_num = int(m_age_guess.group(1)) if m_age_guess else 0
                    # Attempt to detect a nearby 9000-style pack id for this ratio fragment.
                    # Prefer pack ids appearing in the tail immediately after the size token,
                    # then in the left fragment, then anywhere on the line.
                    m_pid1 = RE_9000.search(tail1) or RE_9000.search(ln[:m1.start()]) or RE_9000.search(ln)
                    packid_val = m_pid1.group(1) if m_pid1 else ""
                    # If we found a pack id, persist it for this linecode so other
                    # ratio rows for the same linecode can reuse it. If not found,
                    # try to use an existing mapping for this linecode.
                    if packid_val:
                        try:
                            global_linecode_ratio_packid[lc] = packid_val
                        except Exception:
                            pass
                    else:
                        # fallback to previously-seen ratio pack id for this linecode
                        if lc in global_linecode_ratio_packid:
                            packid_val = global_linecode_ratio_packid.get(lc, "")
                    all_rows.append({
                        "colour": cur_colour,
                        "linecode": lc,
                        "size": age_token,
                        "age_num": age_num,
                        "pack_id": packid_val,
                        "units_in_outer": "",
                        "total_units": total1,
                        "row_type": "RATIO",
                        "raw": ln,
                        RATIO_COL_A: va,
                        RATIO_COL_B: vb,
                    })

                # Process second size occurrence (singles data)
                m2 = multi_matches[1]
                tail2 = ln[m2.end(): m2.end() + 200]
                nums2 = re.findall(r"\b(\d{1,6})\b", tail2)
                # expected sequence after the second 'Years' is: units_in_outer, no_of_outers, total_units
                units_in_outer = nums2[0] if len(nums2) >= 1 else ""
                no_of_outers_2 = nums2[1] if len(nums2) >= 2 else ""
                total2 = nums2[2] if len(nums2) >= 3 else ""
                # attempt to find a pack id (9000) near the second size
                m_pid2 = RE_9000.search(tail2) or RE_9000.search(ln)
                packid_val = m_pid2.group(1) if m_pid2 else ""
                age_token2 = m2.group(0).strip()
                m_age_guess2 = re.search(r"(\d+)", age_token2)
                age_num2 = int(m_age_guess2.group(1)) if m_age_guess2 else 0
                all_rows.append({
                    "colour": cur_colour,
                    "linecode": cur_linecode,
                    "size": age_token2,
                    "age_num": age_num2,
                    "pack_id": packid_val,
                    "units_in_outer": units_in_outer,
                    "units_in_inner": "",
                    "no_of_outers": no_of_outers_2,
                    "total_units": total2,
                    "row_type": "SINGLES",
                    "raw": ln
                })
                # we've handled this line - skip remaining generic parsing
                continue

            # Process singles and ratio sections using global linecode tracking
            if has_singles:
                # find singles entries by 9000 pack ids
                # When the block contains both RATIO and SINGLES, prefer the
                # number after the second 'Years' occurrence (the second numeric
                # token after that occurrence) as the cartons/no_of_outers value.
                used = False
                if has_ratio:
                    # attempt to locate second Age...Years and extract numbers after it
                    age_matches = list(re.finditer(r"Age\s*(\d+)\s*Years", ln, re.IGNORECASE))
                    if len(age_matches) >= 2:
                        sec = age_matches[1]
                        sec_end = sec.end()
                        nums_after = re.findall(r"\b(\d{1,6})\b", ln[sec_end:])
                        if len(nums_after) >= 2:
                            # first number after second 'Years' is units_in_outer,
                            # second number is cartons (no_of_outers)
                            units_outer = nums_after[0]
                            no_of_outers_2 = nums_after[1]
                            total_units = nums_after[2] if len(nums_after) > 2 else (nums[-1] if nums else "")
                            # try to find a pack id on the line
                            m_pid = RE_9000.search(ln)
                            packid_val = m_pid.group(1) if m_pid else ""
                            age_val = sec.group(1)
                            size = f"Age {age_val} Years"
                            all_rows.append({
                                "colour": cur_colour,
                                "linecode": cur_linecode,
                                "size": size,
                                "age_num": int(age_val),
                                "pack_id": packid_val,
                                "units_in_outer": units_outer,
                                # "no_of_outers": no_of_outers_2,
                                "no_of_outers_2": no_of_outers_2,
                                "total_units": total_units,
                                "row_type": "SINGLES",
                                "raw": ln
                            })
                            used = True

                if not used:
                    # Fallback: Look for singles entries on plain text lines. The expected
                    # sequence is: <packid> ... Age <age> ... <units_in_outer> <no_of_outers> [<total_units>]
                    # First try the Age-based pattern
                    for sm in re.finditer(r"(900\d+)\D*Age\s*(\d+)\D*(\d{0,9})\D*(\d{0,9})", ln, re.IGNORECASE):
                        packid_val = sm.group(1)
                        age_val = sm.group(2)
                        units_outer = sm.group(3)
                        # the fourth group is the cartons / no_of_outers on the same line
                        no_of_outers_2 = sm.group(4)
                        size = f"Age {age_val} Years"
                        # append a singles row with the explicitly-captured cartons value
                        all_rows.append({
                            "colour": cur_colour,
                            "linecode": cur_linecode,
                            "size": size,
                            "age_num": int(age_val),  # store numeric age for sorting
                            "pack_id": packid_val,
                            "units_in_outer": units_outer,
                            "total_units": nums[-1] if nums else "",
                            "row_type": "SINGLES",
                            "raw": ln
                       })
                    # Next try a plain-text singles pattern without 'Age' but with size word
                    for sm in re.finditer(r"(900\d+)\s+([A-Za-z][A-Za-z\s\-]{0,20}?)\s+(\d{1,4})\s+(\d{1,4})", ln):
                        packid_val = sm.group(1)
                        size_val = sm.group(2).strip()
                        units_outer = sm.group(3)
                        no_of_outers_2 = sm.group(4)
                        # total_units may appear in the line; if not compute units * cartons
                        total_val = ""
                        more_nums = re.findall(r"\b(\d{1,6})\b", ln[sm.end():])
                        if more_nums:
                            total_val = more_nums[0]
                        elif units_outer.isdigit() and no_of_outers_2.isdigit():
                            total_val = str(int(units_outer) * int(no_of_outers_2))
                        all_rows.append({
                            "colour": cur_colour,
                            "linecode": cur_linecode,
                            "size": size_val,
                            "age_num": 0,
                            "pack_id": packid_val,
                            "units_in_outer": units_outer,
                            "no_of_outers": no_of_outers_2,
                            "total_units": total_val,
                            "row_type": "SINGLES",
                            "raw": ln
                        })
            if has_ratio:
                # Extract the first 'Age X Years' and the numeric tokens following it.
                # The first numeric token after the first 'Years' is the ratio value;
                # the second numeric token (if present) is treated as total_units for the ratio.
                def first_years_and_values(s):
                    # Attempt to find a size token (age, range or 'half' phrasing)
                    size_token = extract_size_token_from_line(s)
                    age_val = None
                    if size_token:
                        # pick a plausible small integer age from the token (prefer <=20)
                        nums_in_token = re.findall(r"(\d+)", size_token)
                        age_val = None
                        for nn in nums_in_token:
                            try:
                                iv = int(nn)
                                if 0 < iv <= 20:
                                    age_val = str(iv)
                                    break
                            except Exception:
                                continue
                        # fallback to first numeric if none plausible found
                        if not age_val and nums_in_token:
                            age_val = nums_in_token[0]
                        # find the position of the size token in the original string and capture numbers after it
                        try:
                            pos = s.lower().index(size_token.lower()) + len(size_token)
                            tail = s[pos:]
                        except Exception:
                            tail = s
                        nums = re.findall(r"\b(\d{1,6})\b", tail)
                    else:
                        # fallback: old behaviour looking for 'Age X Years'
                        m_age_first = re.search(r"Age\s*(\d+)\s*Years", s, re.IGNORECASE)
                        age_val = m_age_first.group(1) if m_age_first else None
                        after_match = re.search(r"Years\b(.*)$", s, re.IGNORECASE)
                        nums = re.findall(r"\b(\d{1,6})\b", after_match.group(1)) if after_match else []
                    return age_val, nums

                # If the line doesn't contain explicit 'Age' tokens but does contain
                # a 9000 pack id and earlier numeric tokens (common in some PDFs),
                # attempt to parse a left-hand ratio fragment like:
                # "NAVY M289143 Small 2 420 M289143 90007 Small 45 2 90 510"
                # where the left-side '2' is the ratio value and '420' the total.
                age_val, nums_after = first_years_and_values(ln)

                if not nums_after:
                    # try left-side heuristic when a 9000 pack id exists
                    m_pid = RE_9000.search(ln)
                    if m_pid:
                        left = ln[: m_pid.start()]
                        left_nums = re.findall(r"\b(\d{1,6})\b", left)
                        if left_nums:
                            # expect pattern: <size> <ratio_value> <total_units>
                            # so second-last is ratio_value and last is total
                            if len(left_nums) >= 2:
                                ratio_value = left_nums[-2]
                                total_units_val = left_nums[-1]
                            else:
                                ratio_value = left_nums[-1]
                                total_units_val = left_nums[-1]
                            # infer a size token from the left fragment using a
                            # size-specific regex (Small/Medium/Large/Extra Large/XXL etc.)
                            size_match = re.search(r"\b(Extra[\s-]*Large|Extra Large|XXL|XL|Small|Medium|Large)\b", left, re.IGNORECASE)
                            size_token = size_match.group(0).strip() if size_match else ""
                            # determine a sensible linecode for the left fragment by
                            # searching the left-side substring (before the 9000 pack id)
                            # Prefer the last seen linecode token in that left fragment.
                            left_lcs = [mm.group(1) for mm in re.finditer(RE_LINECODE_ANY, left)]
                            # filter accidental matches
                            left_lcs = [t for t in left_lcs if not RE_9000.match(str(t)) and not RE_13_BAR.match(str(t))]
                            if left_lcs:
                                # choose the last occurrence to reflect the immediate left-side linecode
                                lcs = [left_lcs[-1]]
                            else:
                                # fallback to any linecodes present in the whole line
                                lcs = [mm.group(1) for mm in re.finditer(RE_LINECODE_ANY, ln)]
                                lcs = [t for t in lcs if not RE_9000.match(str(t)) and not RE_13_BAR.match(str(t))]
                            # if still nothing, use current context or a synthetic placeholder
                            if not lcs:
                                lcs = [cur_linecode or '_NO_LC_']
                            for lc in lcs:
                                va, vb = map_ratio_value(lc, ratio_value)
                                age_token = size_token
                                m_age_guess = re.search(r"(\d+)", age_token)
                                age_num = int(m_age_guess.group(1)) if m_age_guess else 0
                                # Try to capture a nearby 9000 pack id for this synthesized ratio
                                m_pid_l = RE_9000.search(left) or RE_9000.search(ln)
                                packid_val = m_pid_l.group(1) if m_pid_l else ""
                                if packid_val:
                                    try:
                                        global_linecode_ratio_packid[lc] = packid_val
                                    except Exception:
                                        pass
                                else:
                                    if lc in global_linecode_ratio_packid:
                                        packid_val = global_linecode_ratio_packid.get(lc, "")
                                all_rows.append({
                                    "colour": cur_colour,
                                    "linecode": lc,
                                    "size": age_token,
                                    "age_num": age_num,
                                    "pack_id": packid_val,
                                    "units_in_outer": "",
                                    "total_units": total_units_val,
                                    "row_type": "RATIO",
                                    "raw": ln,
                                    RATIO_COL_A: va,
                                    RATIO_COL_B: vb,
                                })
                            # we've synthesized ratio entries for this line, continue
                            continue
                    # nothing numeric to map for ratio on this line
                    continue

                ratio_value = nums_after[0]
                total_units_val = nums_after[1] if len(nums_after) > 1 else nums_after[0]

                # find all linecodes present on this line in appearance order (accept Mxxxx and Bxxxx)
                lcs = [m.group(1) for m in re.finditer(RE_LINECODE_ANY, ln)]
                lcs = [t for t in lcs if not RE_9000.match(str(t)) and not RE_13_BAR.match(str(t))]
                # if no explicit linecode on this line, fall back to current context
                if not lcs and cur_linecode:
                    lcs = [cur_linecode]

                # For each linecode present map the extracted ratio_value to the appropriate 90006/90007 column
                seen_lcs = []
                for lc in lcs:
                    if lc in seen_lcs:
                        continue
                    seen_lcs.append(lc)
                    vcol_a, vcol_b = map_ratio_value(lc, ratio_value)
                    # prefer the extracted size token when available so we preserve
                    # fractional/range text (e.g. '1 to 1 half years') for later
                    # normalization. Fallback to explicit Age N Years when only a
                    # numeric age was found.
                    size = size or (f"Age {age_val} Years" if age_val else "")
                    total_units = total_units_val
                    row = {
                        "colour": cur_colour,
                        "linecode": lc,
                        "size": size,
                        "age_num": int(age_val) if age_val else 0,
                        "total_units": total_units,
                        "row_type": "RATIO",
                        "raw": ln
                    }
                    # assign dynamic ratio column values
                    row[RATIO_COL_A] = vcol_a
                    row[RATIO_COL_B] = vcol_b
                    # Attempt to capture a 9000 pack id associated with this ratio line.
                    # Prefer any 9000 token that appears on the same line; if multiple
                    # exist it's acceptable to take the first as a best-effort mapping.
                    m_pid_row = RE_9000.search(ln)
                    if m_pid_row:
                        row["pack_id"] = m_pid_row.group(1)
                        try:
                            # remember this as the ratio pack id for the linecode
                            if row.get("linecode"):
                                global_linecode_ratio_packid[row.get("linecode")] = row["pack_id"]
                        except Exception:
                            pass
                    else:
                        # if we've previously recorded a ratio pack id for this
                        # linecode, use that as a best-effort mapping
                        lc = row.get("linecode")
                        if lc and lc in global_linecode_ratio_packid:
                            row["pack_id"] = global_linecode_ratio_packid.get(lc, "")
                        else:
                            row["pack_id"] = ""
                    all_rows.append(row)
        
        # Sort rows by age_num, and within each age put RATIO before SINGLES
        def sort_key(row):
            # age_num for primary sort, then 0 for RATIO / 1 for SINGLES to ensure RATIO comes first
            return (row.get("age_num", 0), 0 if row.get("row_type") == "RATIO" else 1)
            
        # If the block contains a 'NO OF OUTERS' summary like 'NO OF OUTERS 5 5',
        m_no = re.search(r"NO\s*OF\s*OUTERS\s+(\d{1,6})(?:\s+(\d{1,6}))?", blk, re.IGNORECASE)
        # if not m_no:
        #     # fallback: find the first occurrence of numbers right after 'Years'
        #     m_no = re.search(r"Age\s*\d+\s*Years\s+(\d{1,6})(?:\s+(\d{1,6}))?", blk, re.IGNORECASE)

        if m_no:
            no1 = m_no.group(1)
            no2 = m_no.group(2) if m_no.group(2) else ""
            for r in all_rows:
                if r.get("row_type") == "RATIO":
                    # map summary values into per-column keys used downstream
                    if r.get(RATIO_COL_A) and not r.get(f"no_of_outers_{RATIO_COL_A}"):
                        r[f"no_of_outers_{RATIO_COL_A}"] = no1
                    if r.get(RATIO_COL_B) and not r.get(f"no_of_outers_{RATIO_COL_B}"):
                        r[f"no_of_outers_{RATIO_COL_B}"] = no2

        all_rows.sort(key=sort_key)
        # Fallback: if our main parsing logic produced no rows for this block,
        # try a simpler table-style extraction for blocks that contain 9000 pack
        # ids and textual sizes like Small/Medium/Large. This handles PDFs
        # where pdfplumber concatenated multiple columns into single lines and
        # the 'Age'-focused parser above fails to detect rows.
        if not all_rows:
            simple_rows = []
            # find explicit singles entries that include a 9000 pack id
            for m in re.finditer(r"(900\d+)\s+([A-Za-z ]{1,20}?)\s+(\d{1,4})\s+(\d{1,4})", blk):
                pid = m.group(1)
                size = m.group(2).strip()
                units = m.group(3)
                cartons = m.group(4)
                simple_rows.append({
                    "colour": "",
                    "linecode": "",
                    "size": size,
                    "pack_id": pid,
                    "units_in_outer": units,
                    "No of Outers_2": cartons,
                    "total_units": str(int(units) * int(cartons)) if units.isdigit() and cartons.isdigit() else "",
                    "row_type": "SINGLES",
                    "raw": blk
                })

            # find left-hand ratio-like entries (linecode + size + two numbers)
            for m in re.finditer(r"([A-Z]+)\s+(B\d{4,8})\s+([A-Za-z ]{1,20}?)\s+(\d{1,4})\s+(\d{1,6})", blk):
                colour = m.group(1)
                lc = m.group(2)
                size = m.group(3).strip()
                ratio_val = m.group(4)
                total = m.group(5)
                simple_rows.append({
                    "colour": colour,
                    "linecode": lc,
                    "size": size,
                    "total_units": total,
                    "row_type": "RATIO",
                    RATIO_COL_A: ratio_val,
                    RATIO_COL_B: "",
                    "raw": blk
                })

            if simple_rows:
                # sort simple rows similarly and use them as the block rows
                simple_rows.sort(key=sort_key)
                all_rows = simple_rows
        order_data["rows"] = all_rows
        order_data["pack_type"] = ("BOTH" if (has_ratio and has_singles) else ("RATIO" if has_ratio else ("SINGLES" if has_singles else "UNKNOWN")))
        result[order] = order_data

    # Inject per-linecode supp style ref into rows for convenience so
    # downstream code that consumes order_packings can see the mapping early.
    try:
        lc_map = globals().get('global_linecode_suppstyle_map', {}) or {}
        if lc_map:
            for order, od in result.items():
                rows = od.get('rows', []) or []
                for r in rows:
                    # only set if not already present
                    if not r.get('supp_style_ref'):
                        lc = (r.get('linecode') or '').strip().upper()
                        if lc and lc in lc_map:
                            r['supp_style_ref'] = lc_map.get(lc)
    except Exception:
        # non-fatal - don't block parsing
        pass

    return result


def reset_parser_state():
    """Reset module-level parser state used across multiple PDF parses.

    This clears mappings such as the global linecode->90006/90007 map so
    processing a new PDF starts from a clean slate.
    """
    global global_linecode_map, global_linecode_order, RATIO_COLS, RATIO_COL_A, RATIO_COL_B, global_linecode_ratio_packid
    # Clear mapping from linecode -> ratio column and the seen order list
    global_linecode_map = {}
    global_linecode_order = []
    # Reset detected ratio columns to defaults to avoid leaking names across files
    RATIO_COLS = ["90006", "90007"]
    RATIO_COL_A = RATIO_COLS[0]
    RATIO_COL_B = RATIO_COLS[1]
    # clear any remembered ratio pack ids per linecode
    global_linecode_ratio_packid = {}
    # clear any remembered mapping of linecode -> supp style ref
    global global_linecode_suppstyle_map
    global_linecode_suppstyle_map = {}
    logger.debug("Parser state reset: cleared global_linecode_map, global_linecode_order and RATIO_COLS")
  # after this line this: "COLOUR LINECODE SIZE 90003 TOTAL LINECODE PACK ID SIZE UNITS IN UNITS IN NO OF OUTERS TOTAL UNITS GRAND TOTAL
  # UNITS OUTER INNER UNITS",  you will see lines like this: type1: WHITE B371746 Age 4 Years 1 5 B371746 90001 Age 4 Years 24 10 240 245
  # type2:Age 7 Years 3 15 90005 Age 7 Years 24 21 504 519
  # type 3: B371747 Age 10 Years 2 10 B371747 90001 Age 10 Years 24 12 288 298. if after years 