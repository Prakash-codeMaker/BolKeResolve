#!/usr/bin/env python3
"""Synthetic commerce Hinglish ASR pilot. No human/customer audio or training."""
import argparse,csv,gc,json,math,os,statistics,sys,time,unicodedata
from collections import defaultdict
from pathlib import Path
import numpy as np,soundfile as sf,torch
from indic_transliteration import sanscript
from indic_transliteration.sanscript import transliterate
from jiwer import cer,wer
from scipy.signal import butter,resample_poly,sosfilt
from transformers import AutoModelForSpeechSeq2Seq,AutoProcessor

MODELS=[
 {"name":"whisper-base-hinglish","id":"abhishekgautamm/whisper-base-hinglish","language":"en","license_note":"MIT model-card tag; training-data provenance not independently cleared"},
 {"name":"whisper-base-general","id":"openai/whisper-base","language":"en","license_note":"Apache-2.0"},
]
SR,TARGET=24000,16000

def norm(s):
 s=transliterate(unicodedata.normalize("NFC",s),sanscript.DEVANAGARI,sanscript.ITRANS).lower()
 out=[]
 for c in s:
  out.append(c if c.isspace() or c.isalnum() or unicodedata.category(c).startswith("M") else " ")
 return " ".join("".join(out).split())

def phrase_hit(text,phrase):
 a,b=norm(text).split(),norm(phrase).split()
 return bool(b) and any(a[i:i+len(b)]==b for i in range(max(0,len(a)-len(b)+1)))

def noise(x,snr,seed):
 rng=np.random.default_rng(seed)
 filt=butter(4,[120,3400],btype="bandpass",fs=SR,output="sos")
 speech=sosfilt(filt,x).astype(np.float32)
 n=rng.normal(0,1,len(x)).astype(np.float32)
 t=np.arange(len(n),dtype=np.float32)/SR
 n+=.25*np.sin(2*np.pi*50*t).astype(np.float32)
 n=sosfilt(filt,n).astype(np.float32)
 n*=float(np.sqrt(np.mean(speech**2)+1e-12))/(10**(snr/20))/max(float(np.sqrt(np.mean(n**2)+1e-12)),1e-9)
 return np.clip(speech+n,-1,1)

def main():
 p=argparse.ArgumentParser()
 p.add_argument("--cases",default="research/shopvoice-lab/commerce_eval_cases.json")
 p.add_argument("--output-dir",default="outputs/shopvoice-commerce-synthetic")
 p.add_argument("--snr-db",type=float,default=15)
 p.add_argument("--max-new-tokens",type=int,default=192)
 p.add_argument("--tts-dir",default="indus-pocket-tts")
 a=p.parse_args()
 torch.set_num_threads(min(4,os.cpu_count() or 1))
 np.random.seed(20261213);torch.manual_seed(20261213)
 out=Path(a.output_dir);out.mkdir(parents=True,exist_ok=True)
 spec=json.loads(Path(a.cases).read_text(encoding="utf-8"));cases=spec["cases"]
 if len(cases)!=spec["count"] or len(cases)<40:raise RuntimeError("Case manifest mismatch")
 ttsdir=Path(a.tts_dir).resolve()
 if not (ttsdir/"speak.py").exists():raise FileNotFoundError(ttsdir/"speak.py")
 os.environ["ID_DIGITS"]="hi"  # Fix the spoken identifier format for reproducible scoring.
 sys.path.insert(0,str(ttsdir))
 from speak import load,synthesize
 print("LOAD_TTS",flush=True);tts,voice=load(int8=True)
 audio_dir=out/"audio";audio_dir.mkdir(exist_ok=True)
 samples=[]
 for i,c in enumerate(cases):
  wav=audio_dir/(c["id"]+"_clean.wav")
  synthesize(tts,voice,c["text"],str(wav))
  x,rate=sf.read(wav,dtype="float32")
  if x.ndim==2:x=x.mean(axis=1)
  if rate!=SR:
   g=math.gcd(int(rate),SR);x=resample_poly(x,SR//g,int(rate)//g).astype(np.float32)
  if x.ndim!=1 or len(x)<SR//2:raise RuntimeError("Bad TTS audio "+c["id"])
  sf.write(wav,x,SR,subtype="PCM_16")
  nx=noise(x,a.snr_db,20261213+i)
  nw=audio_dir/(c["id"]+"_noisy.wav");sf.write(nw,nx,SR,subtype="PCM_16")
  samples.append({**c,"clean":x,"noisy":nx,"duration":len(x)/SR})
  print("TTS",i+1,"/",len(cases),c["id"],flush=True)
 del tts,voice;gc.collect()
 (out/"case_manifest.json").write_text(json.dumps(spec,ensure_ascii=False,indent=2),encoding="utf-8")
 try:
  from huggingface_hub import HfApi
  api=HfApi();revisions={m["id"]:api.model_info(m["id"]).sha for m in MODELS}
  revisions["Indus-Labs/indus-pocket-tts"]=api.model_info("Indus-Labs/indus-pocket-tts").sha
 except Exception as e:revisions={"lookup_error":str(e)}
 (out/"model_revisions.json").write_text(json.dumps(revisions,indent=2),encoding="utf-8")
 all_metrics=[];preds=[]
 for conf in MODELS:
  print("LOAD_ASR",conf["name"],flush=True)
  proc=AutoProcessor.from_pretrained(conf["id"])
  model=AutoModelForSpeechSeq2Seq.from_pretrained(conf["id"],torch_dtype=torch.float32).eval().to("cpu")
  model.generation_config.language=conf["language"];model.generation_config.task="transcribe";model.generation_config.forced_decoder_ids=None
  for condition in ("clean","noisy"):
   refs=[];hyps=[];cats=defaultdict(lambda:{"r":[],"h":[]});total=hits=exact=0;lat=[];aud=0.0
   for i,s in enumerate(samples):
    wav=s[condition]
    audio=resample_poly(wav,TARGET,SR).astype(np.float32)
    inp=proc.feature_extractor(audio,sampling_rate=TARGET,return_tensors="pt")
    t0=time.perf_counter()
    with torch.inference_mode():
     ids=model.generate(input_features=inp.input_features,max_new_tokens=a.max_new_tokens,num_beams=1,language=conf["language"],task="transcribe",no_repeat_ngram_size=3,repetition_penalty=1.1)
    elapsed=time.perf_counter()-t0
    pred=proc.tokenizer.batch_decode(ids,skip_special_tokens=True)[0].strip()
    rn,pn=norm(s["text"]),norm(pred);refs.append(rn);hyps.append(pn)
    cats[s["category"]]["r"].append(rn);cats[s["category"]]["h"].append(pn)
    total+=len(s["anchors"]);hits+=sum(phrase_hit(pred,k) for k in s["anchors"]);exact+=int(rn==pn)
    lat.append(elapsed);aud+=len(audio)/TARGET
    preds.append({"case_id":s["id"],"category":s["category"],"model":conf["name"],"condition":condition,"reference":s["text"],"prediction":pred,"reference_itrans":rn,"prediction_itrans":pn,"exact_normalized_match":rn==pn,"anchor_hits":sum(phrase_hit(pred,k) for k in s["anchors"]),"anchor_total":len(s["anchors"]),"inference_seconds":round(elapsed,4)})
    print(conf["name"],condition,i+1,"/",len(samples),flush=True)
   bycat={k:{"clips":len(v["r"]),"wer":float(wer(v["r"],v["h"])),"cer":float(cer(v["r"],v["h"]))} for k,v in sorted(cats.items())}
   m={"model":conf["name"],"model_id":conf["id"],"model_license_note":conf["license_note"],"condition":condition,"clips":len(refs),"wer_itrans":float(wer(refs,hyps)),"cer_itrans":float(cer(refs,hyps)),"exact_transcript_rate":exact/len(refs),"critical_anchor_recall_proxy":hits/max(1,total),"critical_anchors_hit":hits,"critical_anchors_total":total,"by_category":bycat,"latency_median_seconds":float(statistics.median(lat)),"latency_p95_seconds":float(np.percentile(lat,95)),"total_inference_seconds":round(sum(lat),3),"real_time_factor":round(sum(lat)/max(aud,1e-9),3),"snr_db":a.snr_db if condition=="noisy" else None,"anchor_note":"Exact normalized phrase-preservation proxy; not semantic slot extraction or validated NER.","noise_note":"Algorithmic phone-band noise and 50 Hz hum; not real ambience."}
   all_metrics.append(m);(out/(conf["name"]+"_"+condition+"_metrics.json")).write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding="utf-8")
   print("METRICS",json.dumps(m,ensure_ascii=False),flush=True)
  del model,proc;gc.collect()
 with (out/"all_predictions.csv").open("w",encoding="utf-8",newline="") as f:
  w=csv.DictWriter(f,fieldnames=list(preds[0]));w.writeheader();w.writerows(preds)
 summary={"experiment":"ShopVoice synthetic commerce Hinglish ASR pilot","cases":len(cases),"models":[m["name"] for m in MODELS],"conditions":["clean synthetic","synthetic phone-band noise"],"snr_db":a.snr_db,"training":"none","text":"Original repository-authored phrases","audio":"Indus-Labs/indus-pocket-tts, CC-BY-4.0, attributed","limitations":["One synthetic voice only.","Synthetic speech is not spontaneous real-caller audio.","Algorithmic noise is not real shop/call-centre ambience.","Anchor recall is phrase matching, not semantic extraction.","Hinglish ASR candidate data provenance is not independently cleared.","No production-readiness claim."]}
 (out/"comparison_summary.json").write_text(json.dumps({"summary":summary,"metrics":all_metrics},ensure_ascii=False,indent=2),encoding="utf-8")
 lines=["# ShopVoice Synthetic Commerce Hinglish ASR Pilot","",f"- {len(cases)} original scripted utterances across {len({x['category'] for x in cases})} categories.","- One synthetic TTS voice using Indus-Labs/indus-pocket-tts (CC-BY-4.0).",f"- Clean and synthetic {a.snr_db:g} dB phone-band noise conditions.","- No customer data, CoSHE audio, or training.","","| Model | Condition | WER | CER | Anchor recall | Median latency | RTF |","|---|---|---:|---:|---:|---:|---:|"]
 for m in all_metrics:lines.append(f"| {m['model']} | {m['condition']} | {m['wer_itrans']:.3f} | {m['cer_itrans']:.3f} | {m['critical_anchor_recall_proxy']:.3f} | {m['latency_median_seconds']:.3f}s | {m['real_time_factor']:.3f} |")
 lines+=["","## Limitations","This is a controlled synthetic test, not field evidence. One generated voice and algorithmic noise cannot represent Indian speaker diversity or real acoustics. Anchor recall is exact phrase preservation, not semantic understanding. The Hinglish ASR checkpoint has an MIT model-card tag, but its training-data provenance has not been independently cleared. Do not present these figures as real-customer accuracy or commercial clearance.","","## Attribution","Indus-Labs, indus-pocket-tts, CC-BY-4.0: https://huggingface.co/Indus-Labs/indus-pocket-tts",""]
 (out/"REPORT.md").write_text("\n".join(lines),encoding="utf-8")
 print("DONE",json.dumps(summary,ensure_ascii=False),flush=True)

if __name__=="__main__":main()
