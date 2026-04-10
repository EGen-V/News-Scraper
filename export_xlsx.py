import json
import os
import glob
from pathlib import Path
import pandas as pd

def export_to_xlsx(output_dir="output"):
    jsonl_files = glob.glob(os.path.join(output_dir, "*.jsonl"))
    MAX_ROWS = 1_000_000

    for jpath in jsonl_files:
        src = Path(jpath).stem.replace("_output", "")
        print(f"[{src}] Processing...")
        
        data = []
        chunk_idx = 1
        
        with open(jpath, 'r', encoding='utf-8') as f:
            for i, line in enumerate(f):
                try:
                    data.append(json.loads(line.strip()))
                except Exception:
                    pass
                
                if len(data) >= MAX_ROWS:
                    out_path = os.path.join(output_dir, f"{src}_part{chunk_idx}.xlsx")
                    print(f"  -> Saving {out_path}...")
                    df = pd.DataFrame(data)
                    # Convert lists/dicts to strings to prevent Excel errors
                    for col in df.columns:
                        if df[col].apply(lambda x: isinstance(x, (list, dict))).any():
                            df[col] = df[col].apply(lambda x: json.dumps(x, ensure_ascii=False) if isinstance(x, (list, dict)) else x)
                        
                        # Remove timezone information from dates since Excel doesn't handle tz-aware datetimes well
                        if 'date' in col.lower() or 'time' in col.lower() or col == 'scraped_at':
                            try:
                                df[col] = pd.to_datetime(df[col], errors='ignore').dt.tz_localize(None)
                            except:
                                pass

                    df.to_excel(out_path, index=False)
                    data = []
                    chunk_idx += 1
        
        if data:
            out_path = os.path.join(output_dir, f"{src}_part{chunk_idx}.xlsx" if chunk_idx > 1 else f"{src}.xlsx")
            print(f"  -> Saving {out_path}...")
            df = pd.DataFrame(data)
            # Apply same conversions
            for col in df.columns:
                if df[col].apply(lambda x: isinstance(x, (list, dict))).any():
                    df[col] = df[col].apply(lambda x: json.dumps(x, ensure_ascii=False) if isinstance(x, (list, dict)) else x)
                if 'date' in col.lower() or 'time' in col.lower() or col == 'scraped_at':
                    try:
                        df[col] = pd.to_datetime(df[col], errors='ignore').dt.tz_localize(None)
                    except:
                        pass
            df.to_excel(out_path, index=False)

if __name__ == "__main__":
    export_to_xlsx()
