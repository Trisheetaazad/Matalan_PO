import sys
from pathlib import Path
# ensure project root is on sys.path
proj_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(proj_root))
from src.extractor import parse_pdf

sample = '''COMMERCIAL DETAILS
SUPPLIER DETAILS INVOICE ADDRESS
4628 CENTRO INTERNATIONAL SOURCING Purchase Ledger
Unit 1607 - 8 16F Citicorp Matalan Retail Ltd
Centre No 18 Whitfield Road Perimeter Road
Causeway Bay C Knowsley Industrial Park
N/A Liverpool
3 United Kingdom
880 9678 309309 L33 7SZ
N/A Tel: 0151 556 6000
ORDER NUMBER: B0431389
Destination: UK Destination: UAE
Linecode Pref Code Commodity Code Unit Quantity No Of Packs Unit Quantity No Of Packs
B157682 GSP 6109902000 6109902000 804 26 186 31
B157683 GSP 6109902000 6109902000 714 20 156 26
B157684 GSP 6109902000 6109902000 120 2 0 0
1638 48 342 57
ORDER NUMBER: B0431390
Destination: UK
Linecode Pref Code Commodity Code Unit Quantity No Of Packs
B157682 GSP 6109902000 6109902000 720 12
B157683 GSP 6109902000 6109902000 780 13
1500 25
ORDER NUMBER: B0431391
Destination: UK
Linecode Pref Code Commodity Code Unit Quantity No Of Packs
B157682 GSP 6109902000 6109902000 720 12
B157683 GSP 6109902000 6109902000 780 13
1500 25
ORDER NUMBER: B0431392
Destination: UK
Linecode Pref Code Commodity Code Unit Quantity No Of Packs
B157682 GSP 6109902000 6109902000 720 12
B157683 GSP 6109902000 6109902000 780 13
1500 25
ORDER NUMBER: B0431393
Destination: UK
Linecode Pref Code Commodity Code Unit Quantity No Of Packs
B157682 GSP 6109902000 6109902000 960 16
B157683 GSP 6109902000 6109902000 1020 17
1980 33
"MATALAN RETAIL LTD,L33 7SZ " MUST BE ON ALL PRODUCTS (EXCEPT ",'''

header = parse_pdf.parse_header(sample)
print('order_destinations present:', 'order_destinations' in header)
print(header.get('order_destinations'))
