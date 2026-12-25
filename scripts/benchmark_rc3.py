"""Run the same offline workloads against RC2 and RC3 via PYTHONPATH."""
import argparse
import json
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import ezdxf
from pypdf import PdfWriter

from benchmark_rc2 import cases, floor_case
from saturncad import dxf, oqa, records
from saturncad.paper import check_pdf


def scale_case(count):
    # Fits the viewport at the same reviewed scale for both versions.
    cols=min(100,count)
    rows=(count+cols-1)//cols
    original=floor_case(f"scale-{count}",count,cols,"EQUIPMENT")
    original["sheet"]["scale_denominator"]=max(150,cols*2,rows*3)
    return original


def run(output):
    output.mkdir()
    cases_to_run=cases() | {f"scale_{n}":lambda n=n: scale_case(n) for n in (100,500,1000,5000,10000)}
    results={}
    for name, prepare in cases_to_run.items():
        start=perf_counter()
        job=prepare()
        prepared=perf_counter()
        path=output/(name+".dxf")
        pdf=output/(name+".pdf")
        records.write_json(output/(name+".json"),job)
        doc=dxf.build(job)
        built=perf_counter()
        dxf.save_new(doc,path)
        saved=perf_counter()
        read=ezdxf.readfile(path)
        reopened=perf_counter()
        pure=dxf.audit(read,job)
        audited=perf_counter()
        with patch.object(ezdxf.document.Drawing,"audit",autospec=True,
                          side_effect=ezdxf.document.Drawing.audit) as audited_by_oqa:
            quality=oqa.inspect(path,mode="standard",job=job)
        oqa_done=perf_counter()
        width,height=job["sheet"]["size_mm"]
        writer=PdfWriter()
        writer.add_blank_page(width=width*72/25.4,height=height*72/25.4)
        writer.write(pdf)
        paper=check_pdf(pdf,job)
        end=perf_counter()
        yes=records.clean(pure) and not quality["coverage"].get("failed") and paper["paper_and_crop_ok"]
        results[name]={"seconds":{"input":prepared-start,"build":built-prepared,"write":saved-built,
                                  "read":reopened-saved,"audit":audited-reopened,
                                  "oqa":oqa_done-audited,"paper_fixture":end-oqa_done,"total":end-start},
                       "model_entities":len(read.modelspace()),"dxf_reads":2,"dxf_writes":1,
                       "script_generations":0,"command_subprocesses":0,"retries":0,
                       "oqa_ezdxf_audit_calls":audited_by_oqa.call_count,
                       "failed":not yes,"coverage":quality["coverage"],
                       "fingerprints":{"dxf":records.digest(path),"manifest":records.digest(output/(name+".json"))}}
    records.write_json(output/"metrics.json",
        {"environment":{"ezdxf":ezdxf.__version__},"model_calls":0,"model_context_chars":0,
         "model_input_tokens":0,"model_output_tokens":0,"host_model_usage":"unavailable",
         "native_com_duration":None,"cases":results})
    return all(not case["failed"] for case in results.values())


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    raise SystemExit(0 if run(p.parse_args().directory) else 1)
