# src/extractor/clean_data.py
from ..utils.logger import get_logger
from collections import defaultdict
import re
# parse_pdf module is imported lazily inside functions to avoid heavy
# dependencies (pdfplumber) at module import time.

logger = get_logger(__name__)

def normalize_size(s):
    """Normalize various size/age token formats into a canonical form.

    Supported inputs (examples):
    - "Age 2 - 3 Years" -> "Age 2 - 3 Years"
    - "2-3 years" -> "Age 2 - 3 Years"
    - "1 to 1 half years" -> "Age 1 - 1.5 Years"
    - "1 half year to 2" -> "Age 1.5 - 2 Years"
    - "1 1/2 years" or "1½ years" -> "Age 1.5 Years"
    - "2 years" -> "Age 2 Years"
    """
    if not s:
        return ""
    s_raw = str(s).strip()
    low = s_raw.lower()

    # helper to format numeric values: integer without .0 otherwise keep decimal
    def fmt_num(x):
        try:
            xv = float(x)
            return str(int(xv)) if xv.is_integer() else str(xv)
        except Exception:
            return str(x)

    # parse mixed/unicode fractions into float, return None on failure
    def parse_fractional_number(text):
        if not text:
            return None
        text = str(text).strip()
        # handle unicode vulgar fractions explicitly, e.g. '1½' or '½'
        vul_map = {'½': 0.5, '¼': 0.25, '¾': 0.75}
        m = re.match(r'^(\d+)\s*([¼½¾])$', text)
        if m:
            whole = int(m.group(1)); vf = m.group(2)
            return whole + vul_map.get(vf, 0)
        # lone unicode fraction like '½'
        if text in vul_map:
            return vul_map[text]
        # mixed fraction '1 1/2' or '1  1/2'
        m = re.match(r'^(\d+)\s+(\d+)/(\d+)$', text)
        if m:
            whole = int(m.group(1)); num = int(m.group(2)); den = int(m.group(3))
            return whole + (num / den)
        # simple fraction '1/2'
        m = re.match(r'^(\d+)/(\d+)$', text)
        if m:
            return int(m.group(1)) / int(m.group(2))
        # try float
        try:
            return float(text)
        except Exception:
            return None

    # 1) If already contains 'age' and 'year' try to extract ranges or single
    if 'age' in low and 'year' in low:
        # ranges like 'age 2 - 3 years' or 'age 2 to 3 years'
        m = re.search(r'age\s*(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*year', low)
        if m:
            a = fmt_num(m.group(1)); b = fmt_num(m.group(2))
            return f"Age {a} - {b} Years"
        # single age like 'age 2 years'
        m2 = re.search(r'age\s*(\d+(?:\.\d+)?)\s*year', low)
        if m2:
            return f"Age {fmt_num(m2.group(1))} Years"
        # fallback
        return s_raw.strip()

    # 2) Patterns like '1 to 1 half years' -> 1 to 1.5
    # allow these patterns to appear anywhere in the string (not just at start)
    m = re.search(r'(\d+)\s*to\s*(\d+)\s*half', low)
    if m:
        start = int(m.group(1)); end = int(m.group(2)) + 0.5
        return f"Age {fmt_num(start)} - {fmt_num(end)} Years"

    # 3) Patterns like '1 half year to 2' -> 1.5 to 2
    m = re.search(r'(\d+)\s*half(?:\s*year)?\s*(?:to|-)\s*(\d+)', low) or re.search(r'(\d+)\s*half\s*to\s*(\d+)', low)
    if m:
        start = int(m.group(1)) + 0.5; end = int(m.group(2))
        return f"Age {fmt_num(start)} - {fmt_num(end)} Years"

    # 4) Hyphen or dash ranges like '2 - 3 years' or '2-3 years'
    m = re.search(r'(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)\s*year', low)
    if m:
        a = fmt_num(m.group(1)); b = fmt_num(m.group(2))
        return f"Age {a} - {b} Years"

    # 5) Mixed fraction '1 1/2 years' or '1½ years' or simple '1/2 years'
    m = re.search(r'(\d+\s+\d+/\d+)', low) or re.search(r'(\d+[¼½¾])', s_raw)
    if m:
        val = parse_fractional_number(m.group(1))
        if val is not None:
            return f"Age {fmt_num(val)} Years"

    # 6) single float/integer with optional 'years'
    m = re.search(r'^(\d+(?:\.\d+)?)(?:\s*years?)?$', low)
    if m:
        return f"Age {fmt_num(m.group(1))} Years"

    # fallback: return original trimmed
    return s_raw.strip()

def ensure_int(v, default=0):
    try:
        return int(str(v).strip())
    except Exception:
        return default

def _base_row(header, common):
    base = {
        "Supplier No": header.get("supplier", header.get("supplier_no", "4628")),
        "PO date": header.get("order_date", ""),
        "Buyer": header.get("buyer",""),
        "Order Type": header.get("order_type",""),
        "Season": header.get("season",""),
        "Division": header.get("division",""),
        "Dept": header.get("dept",""),
        "Agent No": header.get("agent",""),
        "COO": header.get("coo",""),
        "Buying Terms": header.get("buying_terms",""),
        "Payment Terms": header.get("payment_terms",""),
        "Shipment Method": header.get("shipping_method",""),
        "Port": header.get("port",""),
        "Currency": header.get("currency",""),
        "Style Description": header.get("style_description",""),
        "Supp Style Ref": common.get("supp_style_ref",""),
        "Destination": common.get("destination","UK"),
        "Order Number": common.get("order_number",""),
        "Line Code": common.get("linecode",""),
        "Pref Code": "GSP",
        "Commodity Code": "6104620000",
        "Color": common.get("color",""),
        "Size": normalize_size(common.get("size","")),
        "Pack Type": "",
        "Pack ID": common.get("pack_id",""),
        "Carton Size": "",
    # 'No of Outers' columns are created dynamically below using the
    # ratio column names detected by the PDF parser. Place a placeholder
    # here for the singles-specific cartons column which keeps its name.
        "Units in Outer": "",
        "Units in Inner": "",
        "No of Outers_2": "",
        "Total No of Outers": "",
        "Total Units": "",
        "13 Digit Upper Barcode": common.get("13_digit_upper_barcode",""),
        "13 Digit Lower Barcode": common.get("13_digit_lower_barcode",""),
        "Qty": "",
        "Order wise Total Units (Ratio)": "",
        "Order wise Total Units (Singles)": "",
        "Total Qty.": "",
        "Packing Instruction": common.get("packing_instruction","")
    }

    # Add dynamic ratio column placeholders using names from parse_pdf module
    try:
        from . import parse_pdf as parse_pdf_module
        ratio_cols = getattr(parse_pdf_module, 'RATIO_COLS', [parse_pdf_module.RATIO_COL_A, parse_pdf_module.RATIO_COL_B])
    except Exception:
        ratio_cols = ["90006", "90007"]

    # create placeholders for each detected ratio column and its cartons column
    for rc in ratio_cols:
        base[rc] = ""
        base[f"No of Outers_{rc}"] = ""

    # convenience primary cartons column (first detected)
    primary_no_out_col = f"No of Outers_{ratio_cols[0]}" if ratio_cols else "No of Outers_90006"

    return base

def flatten_records(extracted):
    header = extracted.get("header", {}) or {}
    box_labels = extracted.get("box_labels", []) or []
    raw_text = extracted.get("raw_text", "") or ""
    delivery = extracted.get("delivery_entries", []) or []
    packing_instructions = extracted.get("packing_instructions", {}) or {"ratio": "", "singles": ""}
    general_instruction = extracted.get("packing_instruction", "")  # fallback instruction

    # dynamic ratio column names from parser module (lazy import)
    try:
        from . import parse_pdf as parse_pdf_module
        ratio_cols = getattr(parse_pdf_module, 'RATIO_COLS', [parse_pdf_module.RATIO_COL_A, parse_pdf_module.RATIO_COL_B])
    except Exception:
        ratio_cols = ["90006", "90007"]

    # If parser provided an empty list for RATIO_COLS, fall back to defaults
    if not ratio_cols:
        ratio_cols = ["90006", "90007"]

    # dynamic primary cartons column (first detected)
    primary_no_out_col = f"No of Outers_{ratio_cols[0]}" if ratio_cols else "No of Outers_90006"

    # Index delivery entries by (linecode, size)
    delivery_index = defaultdict(list)
    for d in delivery:
        key = (d.get("linecode",""), normalize_size(d.get("size","")))
        delivery_index[key].append(d)

    # If order_packings (new parser) is available, prefer it (it's more accurate for DELIVERY+PACKING sections)
    order_packings = extracted.get("order_packings", {}) or {}
    rows = []
    if order_packings:
        # Build rows directly from parsed order packings.
        # Use a per-parsed-row decision (row-level) for mapping instead of the block-level pack_type.
        for order, op in order_packings.items():
            for r in op.get("rows", []):
                # decide row type from parsed keys (explicit row-level detection)
                if any(r.get(rc) or r.get(f"no_of_outers_{rc}") for rc in ratio_cols):
                    row_type = "RATIO"
                elif r.get("pack_id") or r.get("units_in_outer") or r.get("units_in_inner"):
                    row_type = "SINGLES"
                else:
                    # fallback to block-level pack_type if available
                    row_type = op.get("pack_type", "UNKNOWN")

                packing_instr = packing_instructions.get(row_type.lower(), "") or general_instruction
                carton_size = packing_instructions.get(f"{row_type.lower()}_carton", "") or ""

                # try to find matching box_label barcodes by pack_id first
                upper_bar = ""
                lower_bar = ""
                for bl in box_labels:
                    if bl.get("pack_id") and bl.get("pack_id") == r.get("pack_id"):
                        upper_bar = bl.get("13_digit_upper_barcode", "")
                        lower_bar = bl.get("13_digit_lower_barcode", "")
                        break
                # If not found in the section-level box_labels, try a global
                # mapping extracted from the whole PDF text to ensure we pick
                # up pack-level barcodes that might live outside the boxed
                # 'END LABELS' section used earlier.
                if not upper_bar and raw_text:
                    try:
                        # lazy import to avoid heavy deps at module import time
                        from . import parse_pdf as parse_pdf_module
                        global_map = parse_pdf_module._extract_box_barcodes(raw_text)
                        pid = r.get("pack_id")
                        if pid and pid in global_map:
                            upper_bar = global_map[pid].get("13_digit_upper_barcode", "")
                            lower_bar = global_map[pid].get("13_digit_lower_barcode", "")
                    except Exception:
                        # non-fatal: leave bars empty if fallback fails
                        pass
                # Only fall back to matching by linecode+size if the parsed row has
                # no explicit pack_id. This avoids incorrectly assigning a box_label
                # for a B-prefixed inner-pack to a different 9000 pack id when the
                # parsed table already contained a 9000 pack id but it wasn't in
                # the box_labels mapping.
                if not upper_bar and not r.get("pack_id"):
                    for bl in box_labels:
                        if bl.get("linecode") == r.get("linecode") and normalize_size(bl.get("size","")) == normalize_size(r.get("size","")):
                            upper_bar = bl.get("13_digit_upper_barcode", "")
                            lower_bar = bl.get("13_digit_lower_barcode", "")
                            break

                # If this is a SINGLES row and 'no_of_outers' wasn't provided by
                # the parsed table, try to infer it from total_units and
                # units_in_outer (total_units = units_in_outer * no_of_outers).
                if row_type == "SINGLES":
                    no_of_outers_val = r.get("no_of_outers", "")
                    if (not no_of_outers_val) and r.get("units_in_outer") and r.get("total_units"):
                        try:
                            uio = int(str(r.get("units_in_outer")).strip())
                            tu = int(str(r.get("total_units")).strip())
                            if uio > 0 and (tu % uio) == 0:
                                no_of_outers_val = str(tu // uio)
                        except Exception:
                            no_of_outers_val = r.get("no_of_outers", "")
                    # If still missing, try to extract from delivery entries
                    if (not no_of_outers_val):
                        key = (r.get("linecode", ""), normalize_size(r.get("size", "")))
                        entries_for_key = delivery_index.get(key, [])
                        sum_no = 0
                        matched = False
                        for e in entries_for_key:
                            pid = (e.get("packid") or "").strip()
                            if pid and pid == (r.get("pack_id") or ""):
                                matched = True
                                sum_no += ensure_int(e.get("no_of_outers", ""))
                        if not matched:
                            # sum all entries' no_of_outers as a fallback
                            for e in entries_for_key:
                                sum_no += ensure_int(e.get("no_of_outers", ""))
                        if sum_no:
                            no_of_outers_val = str(sum_no)
                    # set the value we will propagate to the Excel cols
                    r["no_of_outers"] = no_of_outers_val

                # determine destination using header-provided mapping if available
                od_map = header.get('order_destinations', {}) or {}
                dest_list = od_map.get(order)
                if dest_list:
                    dest_val = ', '.join(dest_list)
                else:
                    dest_val = header.get('destination', 'UK') or 'UK'

                common = {
                    "supp_style_ref": header.get("supp_style_ref", ""),
                    "destination": dest_val,
                    "order_number": order,
                    "linecode": r.get("linecode", ""),
                    "color": r.get("colour", ""),
                    "size": r.get("size", ""),
                    "pack_id": r.get("pack_id", ""),
                    "13_digit_upper_barcode": upper_bar,
                    "13_digit_lower_barcode": lower_bar,
                    "packing_instruction": packing_instr
                }

                brow = _base_row(header, common)
                # merged item: colour | linecode | size | total
                total_units = r.get("total_units", "") or r.get("total", "") or ""
                merged = " | ".join([x for x in [common.get("color", ""), common.get("linecode", ""), normalize_size(common.get("size", "")), total_units] if x])
                brow["Merged Item"] = merged

                if row_type == "RATIO":
                    brow["Pack Type"] = "Ratio"
                    # Do NOT set the canonical Pack ID for ratio rows; keep it
                    # blank so the dedicated `pack_id_ratio` aggregated field
                    # can carry the 9000-style pack ids instead.
                    brow["Pack ID"] = ""
                    # populate any detected ratio columns
                    for rc in ratio_cols:
                        brow[rc] = r.get(rc, "")
                        brow[f"No of Outers_{rc}"] = r.get(f"no_of_outers_{rc}", "")
                    brow["Total Units"] = str(total_units) if total_units else ""
                    brow["Units in Outer"] = r.get("units_in_outer", "")
                    # keep Qty blank for ratio
                    brow["Qty"] = ""
                    # carton size from pack type table
                    brow["Carton Size"] = carton_size
                    # For ratio rows barcodes must be empty per requirement
                    brow["13 Digit Upper Barcode"] = ""
                    brow["13 Digit Lower Barcode"] = ""
                elif row_type == "SINGLES":
                    brow["Pack Type"] = "Singles"
                    brow["Pack ID"] = r.get("pack_id", "")
                    # Map numbers heuristically: units_in_outer, units_in_inner, no_of_outers, total_units
                    brow["Units in Outer"] = r.get("units_in_outer", "")
                    brow["Units in Inner"] = r.get("units_in_inner", "")
                    # Sanitize any parsed no_of_outers values here: sometimes parsed
                    # cells contain 9000-style pack ids by mistake. Treat numeric
                    # values >1000 as invalid for cartons and clear them. Also try
                    # to extract a small integer when embedded in text.
                    raw_no = r.get("no_of_outers", "")
                    no_val = ""
                    if raw_no:
                        s = str(raw_no).strip()
                        m_exact = re.match(r'^(\d+)$', s)
                        if m_exact:
                            try:
                                if int(m_exact.group(1)) <= 1000:
                                    no_val = m_exact.group(1)
                                else:
                                    # numeric but too large -> likely a pack id, drop it
                                    no_val = ""
                            except Exception:
                                no_val = ""
                        else:
                            # try to find a small integer embedded in the string
                            m_small = re.search(r'(\d{1,3})(?!\d)', s)
                            if m_small:
                                no_val = m_small.group(1)
                    brow["No of Outers_2"] = no_val
                                                # Debug trace removed
                    brow["Total Units"] = r.get("total_units", "")
                    brow["Qty"] = brow["Total Units"]
                    # carton size from pack type table
                    brow["Carton Size"] = carton_size
                    # barcodes (if found)
                    # ensure singles rows have pack id and 13-digit barcodes when possible
                    upper = common.get("13_digit_upper_barcode", "")
                    lower = common.get("13_digit_lower_barcode", "")
                    # If mapping didn't find barcodes but pack_id exists, try to find
                    # nearest 13-digit tokens in the full raw_text (fallback).
                    if (not upper or not lower) and r.get('pack_id') and raw_text:
                        pid = str(r.get('pack_id'))
                        # look for lines containing the pack id and two 13-digit tokens
                        for line in raw_text.splitlines():
                            if pid in line:
                                bars = re.findall(r"(\d{13})", line)
                                if bars:
                                    if not upper and len(bars) >= 1:
                                        upper = bars[0]
                                    if not lower and len(bars) >= 2:
                                        lower = bars[1]
                                    if upper and lower:
                                        break
                        # final attempt: search entire text for packid followed by any 13-digit
                        if (not upper or not lower):
                            m = re.search(rf"{re.escape(pid)}.*?(\d{{13}}).*?(\d{{13}})", raw_text)
                            if m:
                                upper = upper or m.group(1)
                                lower = lower or m.group(2)

                    brow["13 Digit Upper Barcode"] = upper or ""
                    brow["13 Digit Lower Barcode"] = lower or ""

                    # For Excel compatibility, the primary cartons columns are
                    # the dynamic keys created above (no_out_a/no_out_b). We
                    # leave No of Outers_2 as the authoritative singles cartons
                    # column and do not copy it into the dynamic ratio-named
                    # cartons columns here.
                else:
                    # unknown pack type: try best-effort mapping
                    brow["Total Units"] = r.get("total_units", "") or ""
                rows.append(brow)
        # done building from order_packings, return
        # We'll still compute order-wise totals later in this function
    else:
        # For every box-label (product/size/linecode) determine nearby order numbers (if none use order_packings keys or header fallback)
        pack_orders = list(order_packings.keys()) if order_packings else []
        for bl in box_labels:
            linecode = bl.get("linecode", "")
            size = normalize_size(bl.get("size", ""))
            pack_id = bl.get("pack_id", "")
            upper_bar = bl.get("13_digit_upper_barcode", "")
            lower_bar = bl.get("13_digit_lower_barcode", "")
            nearby_orders = bl.get("nearby_order_numbers") or []
            # prefer order numbers parsed from order_packings when available
            if not nearby_orders and pack_orders:
                nearby_orders = pack_orders
            # fallback to header order_numbers if present
            if not nearby_orders and header.get("order_numbers"):
                nearby_orders = header.get("order_numbers")

            # ensure at least one order (if none, create a blank-order entry)
            if not nearby_orders:
                nearby_orders = [""]

            # find delivery entries for this product
            key = (linecode, size)
            entries = delivery_index.get(key, [])

            # Group entries by any order identifier present in the entries themselves.
            # This allows us to detect multiple ratio lists that belong to different orders.
            entries_by_order = defaultdict(list)
            for e in entries:
                # prefer explicit order field if present in delivery entries
                e_order = e.get('order') or e.get('order_number') or e.get('po') or e.get('order_no') or ''
                entries_by_order[e_order].append(e)

            # fallback when entries do not carry per-order info: make a single bucket with empty key
            if not entries_by_order:
                entries_by_order[''] = entries

            # Determine box_label color token for matching if available
            bl_color = ''
            try:
                bl_color = (bl.get('colour') or bl.get('color') or (bl.get('raw','').split()[0] if bl.get('raw') else '')).strip().lower()
            except Exception:
                bl_color = ''

            # For each order number duplicate rows (Option A)
            for order in nearby_orders:
                # prefer entries for this specific order if entries carry order keys
                entries_for_order = entries_by_order.get(order)
                if entries_for_order is None:
                    # if not found, but entries_by_order has a single '' key, use that
                    entries_for_order = entries_by_order.get('', entries)

                # Optionally filter by color/linecode when delivery entries include a colour field
                filtered_entries = []
                for e in entries_for_order:
                    e_col = (e.get('colour') or e.get('color') or '').strip().lower()
                    if bl_color and e_col and bl_color != e_col:
                        # skip entries with different colour
                        continue
                    filtered_entries.append(e)

                # Determine ratio packids and singles existence from filtered entries
                ratio_pids = []
                singles_entries = []
                for e in filtered_entries:
                    pid = (e.get("packid") or "").strip()
                    if pid.startswith("9000"):
                        if pid not in ratio_pids:
                            ratio_pids.append(pid)
                    else:
                        singles_entries.append(e)

                # Sometimes ratio packids are not found; also look for 9000 tokens in raw text
                has_ratio = len(ratio_pids) >= 2 and any(ensure_int(e.get('total_units','')) for e in filtered_entries)
                if not has_ratio and ("9000" in bl.get("raw","") or "9000" in general_instruction):
                    p = re.findall(r"(9000\d+)", bl.get("raw","") + " " + general_instruction)
                    ratio_pids = list(dict.fromkeys(p))
                    has_ratio = len(ratio_pids) >= 2

                # If the box_label itself has a 9000-like pack_id then prefer treating it as ratio
                if pack_id and str(pack_id).strip().startswith('9000'):
                    if pack_id not in ratio_pids:
                        ratio_pids.insert(0, str(pack_id).strip())
                    has_ratio = True

                has_singles = bool(singles_entries) or any((e.get("units_in_outer") or e.get("no_of_outers") or e.get("total_units")) for e in filtered_entries)

                # determine destination using header-provided mapping if available
                od_map = header.get('order_destinations', {}) or {}
                dest_list = od_map.get(order)
                if dest_list:
                    dest_val = ', '.join(dest_list)
                else:
                    dest_val = header.get('destination', 'UK') or 'UK'

                common = {
                    "supp_style_ref": header.get("supp_style_ref",""),
                    "destination": dest_val,
                    "order_number": order,
                    "linecode": linecode,
                    "color": bl.get("raw","" ).split()[0] if bl.get("raw","" ) else "",
                    "size": size,
                    "pack_id": pack_id,
                    "13_digit_upper_barcode": upper_bar,
                    "13_digit_lower_barcode": lower_bar,
                    "packing_instruction": ""  # Will be set based on Pack Type
                }

                # Build Ratio row if ratio packids present for this order
                if has_ratio:
                    rrow = _base_row(header, common)
                    rrow["Pack Type"] = "Ratio"
                    # Ensure Pack ID is blank for ratio rows (we record
                    # 9000-style ids in the ratio-named columns instead)
                    rrow["Pack ID"] = ""
                    # map ratio packids to detected dynamic ratio column names (in order)
                    for idx, rc in enumerate(ratio_cols):
                        rrow[rc] = ratio_pids[idx] if len(ratio_pids) > idx else ""
                    # sum cartons for these packids from filtered entries
                    cartons = {rc: 0 for rc in ratio_cols}
                    units_in_outer = None
                    total_units_calc = 0
                    for e in filtered_entries:
                        pid = (e.get("packid") or "").strip()
                        ui = ensure_int(e.get("units_in_outer",""))
                        no = ensure_int(e.get("no_of_outers",""))
                        tu = ensure_int(e.get("total_units",""))
                        for rc in ratio_cols:
                            if pid == rrow.get(rc):
                                cartons[rc] += no
                        if ui:
                            if units_in_outer is None or ui > units_in_outer:
                                units_in_outer = ui
                        total_units_calc += tu
                    for rc in ratio_cols:
                        rrow[f"No of Outers_{rc}"] = str(cartons[rc]) if cartons[rc] else ""
                    rrow["Units in Outer"] = str(units_in_outer) if units_in_outer else ""
                    no_of_outers_2 = sum(cartons.values())
                    rrow["No of Outers_2"] = ""
                    rrow["Total No of Outers"] = str(no_of_outers_2) if no_of_outers_2 else ""
                    if units_in_outer and no_of_outers_2:
                        rrow["Total Units"] = str(no_of_outers_2 * units_in_outer)
                    else:
                        rrow["Total Units"] = str(total_units_calc) if total_units_calc else ""
                    rrow["Qty"] = ""
                    rrow["Packing Instruction"] = packing_instructions["ratio"] or general_instruction
                    rows.append(rrow)

                # Build Singles row if singles exist
                if has_singles:
                    srow = _base_row(header, common)
                    srow["Pack Type"] = "Singles"
                    srow["Pack ID"] = common.get("pack_id", "")
                    # ensure ratio columns exist but keep them blank for singles
                    for rc in ratio_cols:
                        srow[rc] = ""
                        srow[f"No of Outers_{rc}"] = ""
                    sing_cartons = 0
                    sing_units_in_outer = None
                    sing_total_units = 0
                    for e in filtered_entries:
                        pid = (e.get("packid") or "").strip()
                        if pid.startswith("9000"):
                            continue
                        ui = ensure_int(e.get("units_in_outer",""))
                        no = ensure_int(e.get("no_of_outers",""))
                        tu = ensure_int(e.get("total_units",""))
                        sing_cartons += no
                        if ui:
                            if sing_units_in_outer is None or ui > sing_units_in_outer:
                                sing_units_in_outer = ui
                        sing_total_units += tu
                    if sing_cartons == 0 and filtered_entries and not has_ratio:
                        for e in filtered_entries:
                            ui = ensure_int(e.get("units_in_outer",""))
                            no = ensure_int(e.get("no_of_outers",""))
                            tu = ensure_int(e.get("total_units",""))
                            sing_cartons += no
                            if ui:
                                if sing_units_in_outer is None or ui > sing_units_in_outer:
                                    sing_units_in_outer = ui
                            sing_total_units += tu
                    # leave dynamic cartons blank for singles here (No of Outers_2 authoritative)
                    for rc in ratio_cols:
                        srow[f"No of Outers_{rc}"] = ""
                    srow["Units in Outer"] = str(sing_units_in_outer) if sing_units_in_outer else ""
                    srow["No of Outers_2"] = str(sing_cartons) if sing_cartons else ""
                    try:
                        if srow.get('Pack ID') == '90001' and srow.get('Size') in ('Age 4 Years','Age 10 Years'):
                            logger.info(f"DBG: aggregated srow No of Outers_2 for pack {srow.get('Pack ID')} size {srow.get('Size')} -> {srow.get('No of Outers_2')}")
                    except Exception:
                        pass
                    srow["Total No of Outers"] = str(sing_cartons) if sing_cartons else ""
                    srow["Total Units"] = str(sing_total_units) if sing_total_units else ""
                    srow["Qty"] = str(sing_total_units) if sing_total_units else ""
                    srow["Packing Instruction"] = packing_instructions["singles"] or general_instruction
                    rows.append(srow)

    # Post-process groups: for each (Order Number, Size) keep up to 2 rows

    # Group by (Order Number, Size) and sort sizes ascending for each order
    grouped = defaultdict(list)
    for r in rows:
        key = (r.get("Order Number",""), normalize_size(r.get("Size","")))
        grouped[key].append(r)

    # Sort sizes for each order number
    def size_sort_key(size_str):
        # prefer a float-aware extraction (handles '1.5' and simple integers)
        if not size_str:
            return 0
        m = re.search(r"(\d+(?:\.\d+)?)", str(size_str))
        try:
            return float(m.group(1)) if m else 0
        except Exception:
            return 0

    # Build a mapping: order_number -> list of (size, [rows]) sorted by size
    order_size_map = defaultdict(list)
    for (order, size), group in grouped.items():
        order_size_map[order].append((size, group))
    for order in order_size_map:
        order_size_map[order].sort(key=lambda x: size_sort_key(x[0]))

    final_rows = []
    for order, size_groups in order_size_map.items():
        for size, group in size_groups:
            # collapse multiple rows with same pack type for this (order, size) down to one row
            # prefer the row with highest Total Units for each pack type
            pack_map = defaultdict(list)
            for rr in group:
                ptype = (rr.get('Pack Type','') or '').strip().lower()
                pack_map[ptype].append(rr)

            # pick best row per pack type
            selected = []
            for ptype, lst in pack_map.items():
                # sort by Total Units desc and pick first
                lst.sort(key=lambda x: ensure_int(x.get('Total Units','')), reverse=True)
                selected.append(lst[0])

            if not selected:
                continue

            # if both ratio and singles present ensure Line Code is only on Ratio
            types = { (s.get('Pack Type','') or '').strip().lower(): s for s in selected }
            if 'ratio' in types and 'singles' in types:
                ratio_row = types['ratio']
                singles_row = dict(types['singles'])
                # preserve original linecode for inference before we clear it for output
                singles_row['_orig_linecode'] = types['singles'].get('Line Code') or singles_row.get('Line Code')
                orig_linecode = singles_row.get('_orig_linecode')
                singles_row['Line Code'] = ''
                # Ensure singles row has a valid No of Outers_2 (cartons).
                # If missing, try to infer from Total Units / Units in Outer or
                # from delivery entries as a fallback.
                def _infer_no_of_outers_for_row(row):
                    # prefer existing values
                    val = (row.get('No of Outers_2') or row.get(f"No of Outers_{ratio_cols[0]}", '') or '').strip()
                    if val:
                        return val
                    # try Total Units / Units in Outer
                    tu = row.get('Total Units','')
                    uio = row.get('Units in Outer','')
                    try:
                        if tu and uio:
                            iu = int(str(uio).strip())
                            it = int(str(tu).strip())
                            if iu > 0 and (it % iu) == 0:
                                return str(it // iu)
                    except Exception:
                        pass
                    # fallback to delivery entries
                    # use the original linecode (if present) to match delivery entries
                    key = (orig_linecode or row.get('Line Code',''), normalize_size(row.get('Size','')))
                    entries_for_key = delivery_index.get(key, [])
                    sum_no = 0
                    matched = False
                    for e in entries_for_key:
                        pid = (e.get('packid') or '').strip()
                        if pid and pid == (row.get('Pack ID') or ''):
                            matched = True
                            sum_no += ensure_int(e.get('no_of_outers',''))
                    if not matched:
                        for e in entries_for_key:
                            sum_no += ensure_int(e.get('no_of_outers',''))
                    if sum_no:
                        return str(sum_no)
                    return ''

                raw_inferred = _infer_no_of_outers_for_row(singles_row)
                # sanitize inferred cartons value: reject numeric >1000 and try to
                # extract a small integer if embedded
                def _sanitize_cartons(v):
                    if not v:
                        return ''
                    s = str(v).strip()
                    m_exact = re.match(r'^(\d+)$', s)
                    if m_exact:
                        try:
                            if int(m_exact.group(1)) <= 1000:
                                return m_exact.group(1)
                            return ''
                        except Exception:
                            return ''
                    m_small = re.search(r'(\d{1,3})(?!\d)', s)
                    return m_small.group(1) if m_small else ''

                sanitized_inferred = _sanitize_cartons(raw_inferred)
                singles_row['No of Outers_2'] = sanitized_inferred
                # Keep singles' cartons in No of Outers_2 only; do not mirror into No of Outers
                # Ensure ratio row does NOT carry No of Outers_2 (per requirement)
                ratio_row['No of Outers_2'] = ''
                final_rows.append(ratio_row)
                final_rows.append(singles_row)
            else:
                # keep up to two pack types (if there are more, take top two by Total Units)
                selected.sort(key=lambda x: ensure_int(x.get('Total Units','')), reverse=True)
                final_rows.extend(selected[:2])

    # Remove logic that adds blank rows for missing order numbers, as this causes the last order to be blank if no data exists.

    # sanitize fields: ensure ratio-only and singles-only columns are cleared when not applicable
    for r in final_rows:
        ptype = r.get('Pack Type','') or ''
        if ptype.lower() != 'ratio':
            # clear ratio-only fields
            for rc in ratio_cols:
                r[rc] = ''
            # Clear the primary ratio-specific cartons column for non-singles rows
            if ptype.lower() != 'singles':
                r[f"No of Outers_{ratio_cols[0]}"] = ''
            # always clear other ratio-specific cartons columns for non-ratio
            for rc in ratio_cols[1:]:
                r[f"No of Outers_{rc}"] = ''
            if ptype.lower() != 'singles':
                # clear singles-only fields for non-singles rows
                r['Pack ID'] = ''
                r['Units in Outer'] = r.get('Units in Outer','') if ptype.lower()=='singles' else r.get('Units in Outer','')
                # ensure no accidental singles-only columns remain
                r['Units in Inner'] = ''
                # Ensure No of Outers_2 only appears on singles rows
                r['No of Outers_2'] = ''

    # Final sanitization: ensure No of Outers_2 does not contain pack-id-like values
    # If it does, try to infer a small integer from Total Units / Units in Outer; otherwise clear it.
    for r in final_rows:
        v = r.get('No of Outers_2', '')
        if not v:
            continue
        sv = str(v).strip()
        bad = False
        try:
            if sv.startswith('900'):
                bad = True
            else:
                iv = int(sv)
                if iv > 1000:
                    bad = True
        except Exception:
            # non-integer text -> treat as bad
            bad = True

        if bad:
            # try to infer from Total Units / Units in Outer
            tu = r.get('Total Units', '')
            uio = r.get('Units in Outer', '')
            inferred = ''
            try:
                if tu and uio:
                    iu = int(str(uio).strip())
                    it = int(str(tu).strip())
                    if iu > 0 and (it % iu) == 0:
                        inferred = str(it // iu)
            except Exception:
                inferred = ''
            if inferred:
                r['No of Outers_2'] = inferred
                # Do NOT mirror into No of Outers; keep No of Outers_2 authoritative
            else:
                r['No of Outers_2'] = ''
                # also clear primary dynamic cartons column if it was contaminated
                primary = f"No of Outers_{ratio_cols[0]}"
                if str(r.get(primary,'')).strip().startswith('900'):
                    r[primary] = ''

    # Recompute No of Outers_2 for singles rows using a conservative, reliable
    # approach so we avoid pack-id contamination. Rules (in order):
    # 1) If No of Outers_2 or No of Outers exists and is a small int, use it.
    # 2) Else, if Total Units and Units in Outer are numeric and divisible, use quotient.
    # 3) Else, sum delivery_entries for (linecode,size) but only accept small ints <=1000.
    # 4) Otherwise leave blank.
    def _is_small_int(s):
        try:
            iv = int(str(s))
            return 0 < iv <= 1000
        except Exception:
            return False

    for r in final_rows:
        if (r.get('Pack Type','') or '').strip().lower() != 'singles':
            continue
        # prefer existing sanitized No of Outers_2 first, then the dynamic primary cartons column
        existing = str(r.get('No of Outers_2','') or r.get(f"No of Outers_{ratio_cols[0]}", '') or '').strip()
        final_val = ''
        if existing and _is_small_int(existing):
            final_val = existing
        else:
            # try Total Units / Units in Outer
            tu = r.get('Total Units','')
            uio = r.get('Units in Outer','')
            try:
                if tu and uio:
                    iu = int(str(uio).strip())
                    it = int(str(tu).strip())
                    if iu > 0 and (it % iu) == 0:
                        q = it // iu
                        if 0 < q <= 1000:
                            final_val = str(q)
            except Exception:
                final_val = final_val
        # last resort: sum delivery entries for (linecode,size)
        if not final_val:
            linecode = r.get('Line Code','') or r.get('Line Code'.lower(), '')
            key = (linecode, normalize_size(r.get('Size','')))
            ssum = 0
            entries = delivery_index.get(key, [])
            for e in entries:
                ssum += ensure_int(e.get('no_of_outers',''))
            if ssum and 0 < ssum <= 1000:
                final_val = str(ssum)

        # assign final sanitized cartons
        if final_val:
            r['No of Outers_2'] = final_val
        else:
            r['No of Outers_2'] = ''
            # only clear primary dynamic cartons column if it looks contaminated
            primary = f"No of Outers_{ratio_cols[0]}"
            if str(r.get(primary,'')).strip().startswith('900'):
                r[primary] = ''

    # PROTECT: Ensure singles' No of Outers_2 does NOT get copied into ratio rows
    # For each (Order Number, Size) group that contains both a ratio and singles
    # row, ensure the ratio row's 'No of Outers' was not accidentally set to the
    # singles 'No of Outers_2' value. If the ratio row has no explicit ratio
    # pack mapping (90006/90007 empty) but its 'No of Outers' equals the
    # singles' cartons, clear it to avoid contamination.
    group_map = defaultdict(list)
    for r in final_rows:
        key = (r.get('Order Number',''), normalize_size(r.get('Size','')))
        group_map[key].append(r)

    for key, group in group_map.items():
        has_ratio = any((r.get('Pack Type','') or '').strip().lower() == 'ratio' for r in group)
        has_singles = any((r.get('Pack Type','') or '').strip().lower() == 'singles' for r in group)
        if not (has_ratio and has_singles):
            continue
        # collect singles No of Outers_2 values
        singles_no2 = set([str(r.get('No of Outers_2','')).strip() for r in group if (r.get('Pack Type','') or '').strip().lower()=='singles' and r.get('No of Outers_2')])
        if not singles_no2:
            continue
        for r in group:
            if (r.get('Pack Type','') or '').strip().lower() == 'ratio':
                # if ratio row has no explicit 90006/90007 mapping but its primary
                # cartons column equals one of the singles cartons, clear it
                primary = f"No of Outers_{ratio_cols[0]}"
                no_out = str(r.get(primary,'')).strip()
                if no_out and no_out in singles_no2 and all(not r.get(rc) for rc in ratio_cols):
                    r[primary] = ''
    # remove any private keys used for inference
    for r in final_rows:
        if '_orig_linecode' in r:
            del r['_orig_linecode']

    # ENSURE: 13 Digit Upper Barcode is unique per Order Number
    # For any duplicate within the same order, decrement the numeric value
    # until a unique value is found. This mutates the '13 Digit Upper Barcode'
    # field on the final rows.
    order_upper_seen = defaultdict(set)
    for r in final_rows:
        order = r.get('Order Number','')
        ub = (r.get('13 Digit Upper Barcode') or '').strip()
        if not ub:
            continue
        # if already unique, record and continue
        if ub not in order_upper_seen[order]:
            order_upper_seen[order].add(ub)
            continue
        # else try decrementing until unique (best-effort)
        try:
            val = int(ub)
        except Exception:
            # non-numeric value -> clear it to avoid collisions
            newv = ''
            r['13 Digit Upper Barcode'] = newv
            continue

        newv = ub
        attempts = 0
        while newv in order_upper_seen[order] and attempts < 10000 and val > 0:
            val -= 1
            newv = str(val)
            attempts += 1

        if newv in order_upper_seen[order]:
            # give up and clear to avoid infinite loop
            r['13 Digit Upper Barcode'] = ''
        else:
            r['13 Digit Upper Barcode'] = newv
            order_upper_seen[order].add(newv)

    # Compute order-wise totals (Ratio vs Singles) and Total Qty. grouped by Order Number
    order_map = defaultdict(lambda: {'ratio':0, 'singles':0})
    for r in final_rows:
        order = r.get('Order Number','')
        tu = ensure_int(r.get('Total Units',''))
        if r.get('Pack Type','').lower() == 'ratio':
            order_map[order]['ratio'] += tu
        elif r.get('Pack Type','').lower() == 'singles':
            order_map[order]['singles'] += tu

    # Write back totals
    for r in final_rows:
        order = r.get('Order Number','')
        r['Order wise Total Units (Ratio)'] = str(order_map[order]['ratio']) if order_map[order]['ratio'] else ''
        r['Order wise Total Units (Singles)'] = str(order_map[order]['singles']) if order_map[order]['singles'] else ''
        total = order_map[order]['ratio'] + order_map[order]['singles']
        r['Total Qty.'] = str(total) if total else ''

    # Compute order-wise total no of outers as the sum of 'No of Outers_2' per order
    order_outers = defaultdict(int)
    for r in final_rows:
        order = r.get('Order Number','')
        order_outers[order] += ensure_int(r.get('No of Outers_2',''))

    # Write back total no of outers for each row (same value for all rows in an order)
    for r in final_rows:
        order = r.get('Order Number','')
        val = order_outers.get(order, 0)
        r['Total No of Outers'] = str(val) if val else ''

    # Compute per-(Order Number, Size) totals of Total Units and write to Qty
    # so that every row that shares the same Order Number and Age gets the
    # same aggregated Qty value (sum of Total Units across ratio+singles).
    order_size_totals = defaultdict(int)
    for r in final_rows:
        key = (r.get('Order Number',''), normalize_size(r.get('Size','')))
        order_size_totals[key] += ensure_int(r.get('Total Units',''))

    for r in final_rows:
        key = (r.get('Order Number',''), normalize_size(r.get('Size','')))
        tot = order_size_totals.get(key, 0)
        r['Qty'] = str(tot) if tot else ''
    # Ensure there's a plain 'No of Outers' column for compatibility with
    # older code/tests that expect this field to mirror the singles-specific
    # 'No of Outers_2' when present, otherwise use the primary dynamic cartons
    # column detected earlier.
    primary = primary_no_out_col if 'primary_no_out_col' in locals() else (f"No of Outers_{ratio_cols[0]}" if ratio_cols else "No of Outers_90006")
    for r in final_rows:
        no2 = str(r.get('No of Outers_2') or '').strip()
        if no2:
            r['No of Outers'] = no2
        else:
            # fallback to primary dynamic cartons column
            r['No of Outers'] = str(r.get(primary, '') or '')

        # (no per-linecode mapping applied here in base version)

    # If any Singles rows lack a visible Line Code, they should inherit the
    # Supp Style Ref from the previous Ratio row for the same (Order Number,
    # Size). Apply this even if the singles row already contains a value so
    # we can correct incorrect header-level defaults. Also remember the
    # original ratio linecode in '_orig_linecode' for exporters (do not set
    # the visible 'Line Code').
    for idx, r in enumerate(final_rows):
        if (r.get('Pack Type','') or '').strip().lower() != 'singles':
            continue
        # only attempt if this row lacks a visible Line Code
        lc = (r.get('Line Code') or r.get('linecode') or '').strip()
        if lc:
            continue
        on = r.get('Order Number','')
        sz = normalize_size(r.get('Size',''))
        for j in range(idx-1, -1, -1):
            prev = final_rows[j]
            if prev.get('Order Number','') != on:
                continue
            if normalize_size(prev.get('Size','')) != sz:
                continue
            if (prev.get('Pack Type','') or '').strip().lower() != 'ratio':
                continue
            prev_ss = prev.get('Supp Style Ref')
            if prev_ss:
                # override any existing value on the singles row with the
                # ratio row's Supp Style Ref
                r['Supp Style Ref'] = prev_ss
                prev_lc = (prev.get('Line Code') or prev.get('linecode') or '').strip()
                if prev_lc:
                    r['_orig_linecode'] = prev_lc
                break

    # Apply per-linecode Supp Style Ref mapping where available. This maps any
    # row that has a Line Code (or _orig_linecode) to the per-linecode value
    # extracted earlier in the header parsing step.
    try:
        from . import parse_pdf as parse_pdf_module
        lc_map = getattr(parse_pdf_module, 'global_linecode_suppstyle_map', {}) or {}
    except Exception:
        lc_map = {}

    if lc_map:
        for r in final_rows:
            # Use any explicit linecode present on the row. If the explicit
            # 'Line Code' is missing, fall back to previously-stored
            # '_orig_linecode' (if available) so we can still map rows that
            # were cleared for display but have an original linecode value.
            lc = (r.get('Line Code') or r.get('linecode') or r.get('_orig_linecode') or '').strip().upper()
            if lc and lc in lc_map:
                r['Supp Style Ref'] = lc_map.get(lc)

    # Ensure no row is left without a Line Code. Fill using several fallbacks:
    # 1) _orig_linecode if present
    # 2) previous row with same Order Number and Size and a linecode
    # 3) previous row in the final_rows list with any linecode
    # 4) forward search for any row with a linecode
    for idx, r in enumerate(final_rows):
        cur_lc = (r.get('Line Code') or r.get('linecode') or '').strip()
        if cur_lc:
            # normalize to no-newline uppercase
            cur_lc = cur_lc.replace('\n','').replace('\r','').strip().upper()
            r['Line Code'] = cur_lc
            r['linecode'] = cur_lc
            continue

        # 1) try _orig_linecode
        oc = (r.get('_orig_linecode') or '').strip()
        if oc:
            # If this is a singles row we prefer to keep the visible 'Line Code'
            # empty and preserve the original in '_orig_linecode' for exporters
            # that wish to use it. Only populate the visible Line Code for
            # non-singles rows.
            if (r.get('Pack Type','') or '').strip().lower() == 'singles':
                # keep blank visible Line Code but ensure _orig_linecode exists
                r['_orig_linecode'] = oc
                continue
            oc = oc.replace('\n','').replace('\r','').upper()
            r['Line Code'] = oc
            r['linecode'] = oc
            continue

        # helper to set lc
        def _set_lc_for_row(row, val):
            if not val:
                return False
            v = str(val).replace('\n','').replace('\r','').strip().upper()
            if not v:
                return False
            # If the target row is a singles row, do NOT set the visible
            # Line Code here; instead remember the original as '_orig_linecode'
            if (row.get('Pack Type','') or '').strip().lower() == 'singles':
                if not row.get('_orig_linecode'):
                    row['_orig_linecode'] = v
                return False
            row['Line Code'] = v
            row['linecode'] = v
            return True

        # 2) backward search for same Order Number and Size
        on = r.get('Order Number','')
        sz = normalize_size(r.get('Size',''))
        found = False
        for j in range(idx-1, -1, -1):
            prev = final_rows[j]
            if prev.get('Order Number','') != on:
                continue
            if normalize_size(prev.get('Size','')) != sz:
                continue
            prev_lc = (prev.get('Line Code') or prev.get('linecode') or '').strip()
            if prev_lc and _set_lc_for_row(r, prev_lc):
                found = True
                break

        if found:
            continue

        # 3) backward search for any previous row with a linecode
        for j in range(idx-1, -1, -1):
            prev = final_rows[j]
            prev_lc = (prev.get('Line Code') or prev.get('linecode') or '').strip()
            if prev_lc and _set_lc_for_row(r, prev_lc):
                found = True
                break
        if found:
            continue

        # 4) forward search for any row with a linecode
        for j in range(idx+1, len(final_rows)):
            nxt = final_rows[j]
            nxt_lc = (nxt.get('Line Code') or nxt.get('linecode') or '').strip()
            if nxt_lc and _set_lc_for_row(r, nxt_lc):
                found = True
                break

    return final_rows


