Matalan PO Extractor (pdfplumber + pandas)
=========================================

Overview
--------
This tool extracts structured data from Matalan Purchase Order PDFs and writes an Excel file per PO.
It is configured to create a single, flattened Excel sheet that matches the sample Excel you provided.

Requirements
------------
- Python 3.8+
- Linux (tested)
- VS Code (optional)

Install:
---------
1. Create venv:
   python3 -m venv venv
   source venv/bin/activate

2. Install requirements:
   pip install -r requirements.txt

Project Layout
--------------
- input/ : drop .pdf files here
- output/: produced .xlsx files
- src/: python source

Run
---
From project root:

    source venv/bin/activate
    python -m src.main

This will process all PDFs in `input/` and write XLSX files to `output/`.

Tuning
------
- Update `config.yaml` to change column order, filename template, and parsing options.
- Update regexes in `src/extractor/parse_pdf.py` to tune parsing for other PO layout variants.
