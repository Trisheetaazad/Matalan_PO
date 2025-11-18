from src.extractor.clean_data import flatten_records


def make_extracted_with_order_packings():
    # Build a minimal extracted structure with order_packings that includes
    # both Ratio and Singles rows for one order/size combination.
    extracted = {
        'header': {},
        'box_labels': [],
        'raw_text': '',
        'delivery_entries': [],
        'packing_instructions': {'ratio': '', 'singles': ''},
        'order_packings': {
            'BATCH1': {
                'pack_type': 'BOTH',
                'rows': [
                    # Ratio rows (should not have No of Outers_2)
                    {'order_number': 'BATCH1', 'linecode': 'B371746', 'size': 'Age 3 Years', 'pack_type': 'RATIO', '90006': '1', '90007': '', 'total_units': '5', 'row_type': 'RATIO', 'raw': ''},
                    # Singles row corresponding to same size
                    {'order_number': 'BATCH1', 'linecode': 'B371746', 'size': 'Age 3 Years', 'pack_type': 'SINGLES', 'pack_id': '90003', 'units_in_outer': '', 'total_units': '24', 'no_of_outers': '4', 'row_type': 'SINGLES', 'raw': ''},
                ]
            }
        }
    }
    return extracted


def test_no_of_outers2_only_on_singles():
    extracted = make_extracted_with_order_packings()
    rows = flatten_records(extracted)
    # find rows for BATCH1
    batch_rows = [r for r in rows if r.get('Order Number') == 'BATCH1']
    assert batch_rows, "No rows returned for test order"

    for r in batch_rows:
        ptype = (r.get('Pack Type') or '').lower()
        no2 = r.get('No of Outers_2', '')
        if ptype == 'singles':
            # singles must always have No of Outers_2 non-empty and equal to No of Outers
            assert no2 != '' and no2 is not None, f"Singles row missing No of Outers_2: {r}"
            assert no2 == r.get('No of Outers'), f"Singles No of Outers_2 != No of Outers: {no2} vs {r.get('No of Outers')}"
        else:
            # ratio rows must NOT have No of Outers_2
            assert no2 == '' or no2 is None, f"Ratio row should not have No of Outers_2: {r}"
