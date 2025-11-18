# src/extractor/map_to_output.py
import pandas as pd
from ..utils.logger import get_logger
from pathlib import Path
# src/extractor/map_to_output.py
import re
from pathlib import Path
import yaml

import pandas as pd

from ..utils.logger import get_logger

logger = get_logger(__name__)


def load_config(config_path=None):
    if config_path is None:
        project_root = Path(__file__).resolve().parents[2]
        config_path = project_root / "config.yaml"
    with open(config_path, "r") as f:
        return yaml.safe_load(f)


def rows_to_dataframe(rows, config):
    # Normalize column names from config to strings to avoid YAML-int issues
    cols = config.get('excel_columns', [])
    norm_cols = [str(c) for c in cols]

    # Allow dynamic ratio column names (e.g. 90006/90007) detected by parser
    ratio_cols = []
    try:
        from . import parse_pdf as parse_pdf_module

        ratio_cols = getattr(parse_pdf_module, 'RATIO_COLS', []) or []
    except Exception:
        # parser not available or import failed; leave ratio_cols empty
        ratio_cols = []

    # Map configured tokens (9000 placeholders and No of Outers_<token>) to detected ones
    detected_iter = iter(ratio_cols)
    mapped = []
    for c in norm_cols:
        cs = str(c)
        # Generic 'No of Outers' maps to primary detected cartons column
        if cs == 'No of Outers':
            mapped.append(f"No of Outers_{ratio_cols[0]}" if ratio_cols else cs)
            continue

        # Explicit 'No of Outers_<suffix>' handling
        if cs.startswith('No of Outers_'):
            suffix = cs.split('No of Outers_', 1)[1]
            if suffix in ratio_cols:
                mapped.append(cs)
                continue
            if re.match(r"^9000\d+$", suffix):
                try:
                    nxt = next(detected_iter)
                    mapped.append(f"No of Outers_{nxt}")
                except StopIteration:
                    mapped.append(cs)
                continue
            mapped.append(cs)
            continue

        # If the configured column is a 9000-style token, map it to detected ones
        if re.match(r"^9000\d+$", cs):
            if cs in ratio_cols:
                mapped.append(cs)
                continue
            try:
                nxt = next(detected_iter)
                mapped.append(nxt)
            except StopIteration:
                mapped.append(cs)
            continue

        # Default preserve
        mapped.append(cs)

    norm_cols = mapped

    # Note: do NOT force-add detected ratio/carton columns here. We'll consult
    # the actual parsed rows (DataFrame) to decide which dynamic columns to
    # include in the final output. This keeps the output free of phantom
    # "No of Outers_<id>" columns when they don't actually exist in the data.

    df = pd.DataFrame(rows)

    # Ensure new required output columns exist so we can populate and order them
    for _c in ['pack_id_ratio', 'units_of_outer_ratio', 'no_of_outers_ratio']:
        if _c not in df.columns:
            df[_c] = ""

    # Determine candidate ratio columns: prefer provided ratio_cols, but also
    # fall back to any dataframe columns that match the '^9000\d+$' pattern.
    detected_ratio_cols = [rc for rc in ratio_cols if rc and rc in df.columns]
    if not detected_ratio_cols:
        detected_ratio_cols = [c for c in df.columns if isinstance(c, str) and re.match(r"^9000\d+$", c)]

    # Populate the new aggregated columns for rows that are ratio pack types.
    # For each ratio row we will:
    #  - collect pack ids from any detected ratio columns (values that look like '9000...')
    #  - sum numeric values found in any detected ratio columns into units_of_outer_ratio
    #  - sum numeric values found in corresponding No of Outers_<rc> columns into no_of_outers_ratio
    if 'Pack Type' in df.columns:
        for idx in df.index:
            try:
                ptype = str(df.at[idx, 'Pack Type'] or '').strip().lower()
            except Exception:
                ptype = ''
            if ptype == 'ratio':
                pack_ids = []
                units_sum = 0
                no_out_sum = 0
                # Prefer to use parser's mapping from linecode -> ratio column
                # (global_linecode_map) so that pack_id_ratio holds the 9000
                # column name assigned to the linecode rather than values
                # found in per-size cells. This ensures the same pack id is
                # reported for all ratio rows of a given linecode.
                try:
                    from . import parse_pdf as parse_pdf_module
                    linecode_map = getattr(parse_pdf_module, 'global_linecode_map', {}) or {}
                except Exception:
                    linecode_map = {}

                # Read the Line Code from the dataframe; fallback to 'linecode'
                linecode_col_candidates = ['Line Code', 'linecode', 'LineCode']
                linecode_val = ''
                for lc in linecode_col_candidates:
                    if lc in df.columns:
                        linecode_val = str(df.at[idx, lc] or '').strip()
                        if linecode_val:
                            break

                assigned_col = linecode_map.get(linecode_val) if linecode_val else None

                # Always compute numeric aggregations across detected ratio columns
                # for units_of_outer_ratio and no_of_outers_ratio (preserve previous behavior).
                for rc in detected_ratio_cols:
                    try:
                        val = df.at[idx, rc]
                    except Exception:
                        val = ''
                    sval = str(val).strip() if val is not None else ''
                    # accumulate numeric unit values
                    try:
                        if sval and not re.match(r"^9000\d+$", sval):
                            units_sum += int(float(sval))
                    except Exception:
                        pass

                    cartons_col = f"No of Outers_{rc}"
                    if cartons_col in df.columns:
                        try:
                            cv = df.at[idx, cartons_col]
                            scv = str(cv).strip() if cv is not None else ''
                            if scv:
                                no_out_sum += int(float(scv))
                        except Exception:
                            pass

                    # Collect pack id-like values from the cells only when we
                    # don't have an assigned column from the parser mapping.
                    if not assigned_col:
                        if re.match(r"^9000\d+$", sval):
                            if sval not in pack_ids:
                                pack_ids.append(sval)

                # If parser assigned a column for this linecode prefer that as the
                # canonical pack_id_ratio (keeps same value across linecode rows)
                if assigned_col:
                    pack_ids = [assigned_col]

                df.at[idx, 'pack_id_ratio'] = ','.join(pack_ids) if pack_ids else ''
                df.at[idx, 'units_of_outer_ratio'] = str(units_sum) if units_sum else ''
                df.at[idx, 'no_of_outers_ratio'] = str(no_out_sum) if no_out_sum else ''

    # Helper to identify ratio-related tokens, but explicitly exclude the
    # canonical 'No of Outers_2' which must always remain part of the base
    # output and must not be treated as a removable/dynamic ratio token.
    def is_ratio_token(x):
        try:
            s = str(x)
            if s == 'No of Outers_2':
                return False
            return bool(re.match(r"^9000\d+$", s)) or (isinstance(x, str) and s.startswith('No of Outers_'))
        except Exception:
            return False

    base_cols = [c for c in norm_cols if not is_ratio_token(c)]

    # Build final column order: insert each ratio column and its corresponding
    # "No of Outers_<rc>" immediately after the 'Size' column (first occurrence).
    final_cols = []
    inserted = False
    # ensure we only insert the pack-ratio helper columns once
    inserted_pack_fields = False
    # Determine which detected ratio columns actually appear in the parsed rows
    # (either as the ratio column itself or its cartons column). Only inject
    # those that exist in the DataFrame. This prevents adding columns for
    # detected headers that didn't produce any parsed values.
    for c in base_cols:
        final_cols.append(c)
        if (not inserted) and str(c).strip().lower() == 'size':
            # We intentionally do NOT inject the raw ratio (9000...) columns
            # or their per-rc cartons columns into the final Excel output.
            # Their information is aggregated into the helper columns
            # 'pack_id_ratio', 'units_of_outer_ratio' and 'no_of_outers_ratio'.
            inserted = True

        # Insert the new helper columns immediately after the Pack Type column
        if (not inserted_pack_fields) and str(c).strip().lower() == 'pack type':
            final_cols.append('pack_id_ratio')
            final_cols.append('units_of_outer_ratio')
            final_cols.append('no_of_outers_ratio')
            inserted_pack_fields = True

    # Do not append raw ratio columns in the fallback either; they should not
    # appear in the final Excel output per requirement.

    # If Pack Type was not present in base_cols (rare), append helper columns at end
    if not inserted_pack_fields:
        final_cols.append('pack_id_ratio')
        final_cols.append('units_of_outer_ratio')
        final_cols.append('no_of_outers_ratio')

    # ensure all final columns exist in the dataframe; but do NOT create a
    # phantom 'No of Outers_<id>' unless it's part of final_cols (i.e. present).
    for c in final_cols:
        if c not in df.columns:
            df[c] = ""

    # maintain exact order as strings
    df = df[final_cols]
    return df


def write_excel(df, out_path):
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    # Extract numeric age from Size column for sorting
    def extract_age(size):
        if pd.isna(size) or size == '':
            return 0
        s = str(size)
        # Look for a range 'Age X - Y Years' or 'Age X-Y Years' and return the starting age
        m_range = re.search(r'Age\s*(\d+(?:\.\d+)?)\s*[-]\s*(\d+(?:\.\d+)?)\s*Years', s)
        if m_range:
            try:
                return float(m_range.group(1))
            except Exception:
                return 0
        # Look for single age 'Age N Years'
        m_single = re.search(r'Age\s*(\d+(?:\.\d+)?)\s*Years', s)
        if m_single:
            try:
                return float(m_single.group(1))
            except Exception:
                return 0
        # fallback: try to extract any leading number (including decimals)
        m_any = re.search(r'(\d+(?:\.\d+)?)', s)
        if m_any:
            try:
                return float(m_any.group(1))
            except Exception:
                return 0
        return 0

    # Add temporary column for age sorting
    if 'Size' in df.columns:
        df['_age_sort'] = df['Size'].apply(extract_age)
    else:
        df['_age_sort'] = 0

    # Sort by Order Number first, then by age within each order
    sort_keys = [k for k in ['Order Number', '_age_sort'] if k in df.columns]
    df = df.sort_values(by=sort_keys, ascending=[True] * len(sort_keys))

    # Remove temporary sort column
    if '_age_sort' in df.columns:
        df = df.drop('_age_sort', axis=1)

    # Columns that should be visually merged across the Excel output.
    order_level = [
        'Total No of Outers',
        'Order wise Total Units (Ratio)',
        'Order wise Total Units (Singles)',
        'Total Qty.'
    ]
    size_level = ['Qty']

    # Normalize any dynamic carton columns (No of Outers_<suffix>) for display
    for c in list(df.columns):
        if isinstance(c, str) and c.startswith('No of Outers_'):
            df[c] = df[c].astype(str).replace('^(?!$)', '', regex=True)

    # Group by merge columns and merge cells
    if 'Order Number' in df.columns:
        for order_num in df['Order Number'].unique():
            order_mask = df['Order Number'] == order_num
            order_df = df[order_mask]

            # Blank order-level columns across the whole order (keep in first row only)
            for col in order_level:
                if col not in order_df.columns:
                    continue
                unique_vals = order_df[col].unique()
                for val in unique_vals:
                    if pd.notna(val) and val != '':
                        val_mask = order_mask & (df[col] == val)
                        first = True
                        for idx in df[val_mask].index:
                            if not first:
                                df.at[idx, col] = ''
                            first = False

            # Blank size-level columns per (Order, Size)
            if 'Size' in order_df.columns:
                for size in order_df['Size'].unique():
                    size_mask = order_mask & (df['Size'] == size)
                    size_df = df[size_mask]
                    for col in size_level:
                        if col not in size_df.columns:
                            continue
                        unique_vals = size_df[col].unique()
                        for val in unique_vals:
                            if pd.notna(val) and val != '':
                                val_mask = size_mask & (df[col] == val)
                                first = True
                                for idx in df[val_mask].index:
                                    if not first:
                                        df.at[idx, col] = ''
                                    first = False

    df.to_excel(out, sheet_name="PO", index=False)


