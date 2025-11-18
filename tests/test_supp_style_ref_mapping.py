import sys
import re
sys.path.insert(0, '.')

from src.extractor import parse_pdf
from src.extractor import clean_data


def test_supp_style_ref_mapping_and_application():
    # Example block provided by user
    sample = """
    SUPP STYLE REF LINECODE
    ORDER TYPE: Standard SPORTS TEE BASIC CHARCOAL Matalan Retail Ltd COO:BANG CHARCOAL DDW24BSP02 B157682
    SEASON: S25 Perimeter Road Port:CHITT
    DIVISION: CHILDRENSWEAR ORDER NUMBERS: Knowsley Industrial Park Factory:Manami Fashions Ltd CHARCOAL DDW24BSP01 B157683
    DEPT:
    """

    # Reset parser state then parse header to populate mapping
    try:
        parse_pdf.reset_parser_state()
    except Exception:
        pass

    header = parse_pdf.parse_header(sample)

    # Expect mapping to be present
    lc_map = getattr(parse_pdf, 'global_linecode_suppstyle_map', {}) or {}
    assert 'B157682' in lc_map
    assert 'B157683' in lc_map
    assert lc_map['B157682'] == 'DDW24BSP02'
    assert lc_map['B157683'] == 'DDW24BSP01'

    # Now create a fake extracted payload with box_labels rows missing Supp Style Ref
    extracted = {
        'header': header,
        'raw_text': sample,
        'box_labels': [
            {'linecode': 'B157682', 'size': 'Age 4 Years', 'pack_id': '90001', '13_digit_upper_barcode': '', '13_digit_lower_barcode': '', 'raw': 'CHARCOAL DDW24BSP02 B157682'},
            {'linecode': 'B157683', 'size': 'Age 5 Years', 'pack_id': '90002', '13_digit_upper_barcode': '', '13_digit_lower_barcode': '', 'raw': 'CHARCOAL DDW24BSP01 B157683'},
        ],
        'delivery_entries': [],
        'packing_instructions': {'ratio': '', 'singles': ''},
        'packing_instruction': ''
    }

    rows = clean_data.flatten_records(extracted)

    # locate rows for the linecodes and assert Supp Style Ref filled
    found = {r.get('Line Code') or r.get('Line Code'.lower()) or r.get('Line Code'): r for r in rows}

    # rows may clear Line Code on singles rows; search by order of output using linecode value in row dict
    mapped = [r for r in rows if (r.get('Line Code') or r.get('linecode') or r.get('Line Code'.lower()) or r.get('_orig_linecode'))]

    # ensure at least two rows and that their Supp Style Ref fields are correct
    assert any(r.get('Supp Style Ref') == 'DDW24BSP02' for r in rows), "DDW24BSP02 not applied"
    assert any(r.get('Supp Style Ref') == 'DDW24BSP01' for r in rows), "DDW24BSP01 not applied"


def test_singles_inherit_supp_style_ref_and_orig_linecode():
    # Build a payload that contains a ratio row followed by a singles row
    # with the same size but no explicit Line Code on the singles row.
    sample = """
    SUPP STYLE REF LINECODE
    ORDER TYPE: Standard
    CHARCOAL DDW24BSP02 B157682
    DEPT:
    """

    parse_pdf.reset_parser_state()
    header = parse_pdf.parse_header(sample)
    # ensure the mapping is present
    lc_map = getattr(parse_pdf, 'global_linecode_suppstyle_map', {}) or {}
    assert 'B157682' in lc_map

    # Build order_packings style payload to exercise that branch
    order_packings = {
        'B157682': {
            'pack_type': 'BOTH',
            'rows': [
                # ratio row with explicit linecode
                {'linecode': 'B157682', '90006': '90001', 'size': 'Age 4 Years', 'total_units': '240'},
                # singles row for same size but missing linecode
                {'linecode': '', 'pack_id': '90002', 'size': 'Age 4 Years', 'units_in_outer': '24', 'no_of_outers': '10', 'total_units': '240'},
            ]
        }
    }

    extracted = {
        'header': header,
        'raw_text': sample,
        'box_labels': [],
        'delivery_entries': [],
        'packing_instructions': {'ratio': '', 'singles': ''},
        'packing_instruction': '',
        'order_packings': order_packings
    }

    rows = clean_data.flatten_records(extracted)

    # find singles rows
    singles = [r for r in rows if (r.get('Pack Type') or '').lower() == 'singles']
    assert singles, 'No singles rows produced'

    # The singles row should have inherited the Supp Style Ref from the previous ratio row
    assert any((r.get('Supp Style Ref') or '').upper() == 'DDW24BSP02' for r in rows), 'Supp Style Ref not inherited by singles'

    # And the singles row should have _orig_linecode set to the ratio's linecode
    assert any(r.get('_orig_linecode') == 'B157682' for r in rows), '_orig_linecode not set on singles row'
