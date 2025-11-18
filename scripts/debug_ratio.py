import sys
from pprint import pprint
# ensure project root on path so we can import package modules using 'src.'
import os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.extractor.parse_pdf import parse_order_packings

sample = '''ORDER NUMBER : TEST001
BUYT
DELIVERY AND PACKING INSTRUCTIONS
RATIO
B371746 Age 4 Years 1
B371747 Age 4 Years 24
MATALAN Purchase Order Supplier Copy

ORDER NUMBER : TEST002
BUYT
DELIVERY AND PACKING INSTRUCTIONS
RATIO
B371746 Age 6 Years 2
B371747 Age 6 Years 30
MATALAN Purchase Order Supplier Copy
'''

res = parse_order_packings(sample)
print('\n=== parse_order_packings output ===')
pprint(res)

# also print global mapping if present
try:
    from src.extractor.parse_pdf import global_linecode_map, first_global_linecode, second_global_linecode
    print('\n=== GLOBAL LINECODE MAP ===')
    pprint({'first': first_global_linecode, 'second': second_global_linecode, 'map': global_linecode_map})
except Exception as e:
    print('No global mapping found:', e)
