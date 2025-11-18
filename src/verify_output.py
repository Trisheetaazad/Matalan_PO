import pandas as pd
from pathlib import Path
import sys

def verify_output(excel_path):
    """Verify the ratio value mapping in the output Excel."""
    df = pd.read_excel(excel_path)
    
    # Group by Order Number and filter for ratio rows
    ratio_groups = df[df['Pack Type'] == 'Ratio'].groupby('Order Number')
    
    for order, group in ratio_groups:
        print(f"\nOrder Number: {order}")
        
        # Get unique linecodes and their ratio values
        linecodes = []
        for _, row in group.iterrows():
            linecode = row['Line Code']
            if not pd.isna(linecode) and linecode and linecode not in linecodes:
                linecodes.append(linecode)
                print(f"\nLinecode: {linecode}")
                print(f"90006 value: {row['90006']}")
                print(f"90007 value: {row['90007']}")
                print(f"Total Units: {row['Total Units']}")

if __name__ == "__main__":
    output_dir = Path("output")
    excel_files = list(output_dir.glob("*.xlsx"))
    
    if not excel_files:
        print("No Excel files found in output directory")
        sys.exit(1)
        
    verify_output(excel_files[0])