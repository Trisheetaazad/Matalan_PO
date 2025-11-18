# src/main.py
import yaml
from pathlib import Path
from src.utils.file_helpers import ensure_folders, list_pdfs
from src.utils.logger import get_logger
from src.extractor import parse_pdf
from src.extractor.clean_data import flatten_records
from src.extractor.map_to_output import rows_to_dataframe, write_excel, load_config
import sys

logger = get_logger(__name__)

def main():
    # find config
    project_root = Path(__file__).resolve().parents[1]
    cfg_path = project_root / "config.yaml"
    if not cfg_path.exists():
        cfg_path = Path(__file__).resolve().parents[2] / "config.yaml"
    cfg = load_config(cfg_path)

    input_folder = cfg['po'].get('batch_input_folder','input')
    output_folder = cfg['po'].get('output_folder','output')
    supplier_default = cfg['po'].get('supplier_no_default','4628')
    ensure_folders(input_folder, output_folder)

    pdfs = list_pdfs(input_folder)
    if not pdfs:
        logger.info("No PDFs found in %s", input_folder)
        return

    # Process each PDF separately (one at a time). For each PDF we reset any
    # parser-module state so data from previous PDFs does not leak.
    for pdf in pdfs:
        # reset supplier visibility to default for each PDF so missing headers
        # in one file don't inherit values from previous files
        supplier_seen = supplier_default

        try:
            # reset module-level parser globals before parsing this PDF
            try:
                parse_pdf.reset_parser_state()
            except Exception:
                # if reset function isn't available for some reason, continue
                pass

            extracted = parse_pdf.extract_all(pdf)
            header = extracted.get("header", {}) or {}
            if header.get("supplier"):
                supplier_seen = header.get("supplier")

            rows = flatten_records(extracted)
            # attach source if needed
            for r in rows:
                r["_source_pdf"] = Path(pdf).name

            if not rows:
                logger.info("No data extracted from %s", pdf)
                continue

            cfg = load_config(cfg_path)

            # Prepare dataframe containing all rows (Singles + Ratio)
            df_all = rows_to_dataframe(rows, cfg)

            # Name the output file after the input PDF, prefixed with 'output_'
            out_file = Path(output_folder) / f"output_{Path(pdf).stem}.xlsx"
            write_excel(df_all, out_file)

            logger.info("Wrote output for %s: %s", pdf, out_file)

        except Exception as e:
            logger.exception("Failed processing %s : %s", pdf, e)

if __name__ == "__main__":
    main()


