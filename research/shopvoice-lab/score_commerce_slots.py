#!/usr/bin/env python3
"""Conservative numeric-slot scoring for Hindi/Hinglish ASR hypotheses."""
import argparse, csv, json, re, unicodedata
from collections import defaultdict
from pathlib import Path

DIGITS = {
 "shunya":"0","shoonya":"0","sunya":"0","zero":"0","ek":"1","one":"1",
 "do":"2","two":"2","teen":"3","three":"3","chaar":"4","char":"4","four":"4",
 "paanch":"5","panch":"5","five":"5","chhe":"6","che":"6","chey":"6","six":"6",
 "saat":"7","sat":"7","saath":"7","seven":"7","aath":"8","ath":"8","eight":"8",
 "nau":"9","nav":"9","nine":"9"
}
SMALL = {
 **{k:int(v) for k,v in DIGITS.items()},
 "ten":10,"eleven":11,"twelve":12,"thirteen":13,"fourteen":14,"fifteen":15,
 "sixteen":16,"seventeen":17,"eighteen":18,"nineteen":19,"twenty":20,"thirty":30,
 "forty":40,"fifty":50,"sixty":60,"seventy":70,"eighty":80,"ninety":90,
 "dus":10,"das":10,"gyarah":11,"barah":12,"bara":12,"terah":13,"chaudah":14,
 "pandrah":15,"solah":16,"sola":16,"satrah":17,"atharah":18,"unnis":19,
 "bees":20,"teis":23,"chaubis":24,"pachis":25,"chhabis":26,"sattais":27,
 "athais":28,"untees":29,"tees":30,"ikattis":31,"battis":32,"taintis":33,
 "chauntis":34,"paintis":35,"chhattis":36,"saintis":37,"adtis":38,"untalis":39,
 "chalis":40,"iktalis":41,"bayalis":42,"taitalis":43,"chawalis":44,
 "paintalis":45,"chhiyalis":46,"saintalis":47,"adtalis":48,"unchaas":49,
 "pachas":50,"ikyavan":51,"bavan":52,"tirpan":53,"chauvan":54,"pachpan":55,
 "chhappan":56,"satavan":57,"athavan":58,"unsath":59,"sath":60,"iksath":61,
 "basath":62,"tirsath":63,"chaunsath":64,"painsath":65,"chhiyasath":66,
 "sadsath":67,"adsath":68,"unhattar":69,"sattar":70,"ikhattar":71,
 "bahattar":72,"tihattar":73,"chauhattar":74,"pachhattar":75,"chhihattar":76,
 "satattar":77,"athattar":78,"unasi":79,"assi":80,"ikyasi":81,"bayasi":82,
 "tirasi":83,"chaurasi":84,"pachasi":85,"chhiyasi":86,"sattasi":87,
 "athasi":88,"navasi":89,"nabbe":90,"ikyanve":91,"baanve":92,"tiranve":93,
 "chauranve":94,"pachanve":95,"chhiyanve":96,"sattanve":97,"athanve":98,
 "ninyanve":99,"ninanve":99,"nyanve":99,"ninyaanve":99
}
SCALES={"hundred":100,"sau":100,"thousand":1000,"hajar":1000,"hazar":1000,
        "hazaar":1000,"lakh":100000,"lakhs":100000,"crore":10000000}

def tokenize(text):
 text=unicodedata.normalize("NFKC",str(text)).lower()
 text=re.sub(r"(?<=\d),(?=\d)","",text)
 return re.findall(r"[a-z]+|\d+",text)

def parse_cardinal(words):
 total=current=0
 for word in words:
  if word=="and": continue
  if word in SCALES:
   scale=SCALES[word]
   if scale==100: current=(current or 1)*100
   else: total+=(current or 1)*scale; current=0
  elif word in SMALL: current+=SMALL[word]
  else: return None
 return total+current

def candidates(text):
 raw=str(text); words=tokenize(raw); digit=set(); cardinal=set()
 for match in re.finditer(r"(?<![A-Za-z])\d+(?:[\s,./-]+\d+)*(?![A-Za-z])",raw):
  parts=re.findall(r"\d+",match.group(0))
  if len(parts)==1: digit.add(int(parts[0]))
  elif len("".join(parts))>=2: digit.add(int("".join(parts)))
 i=0
 while i<len(words):
  if words[i] in DIGITS:
   j=i; seq=[]
   while j<len(words) and words[j] in DIGITS: seq.append(DIGITS[words[j]]); j+=1
   if len(seq)>=2: digit.add(int("".join(seq)))
   i=j
  else: i+=1
 valid=set(SMALL)|set(SCALES)|{"and"}; i=0
 while i<len(words):
  if words[i] not in valid: i+=1; continue
  j=i
  while j<len(words) and words[j] in valid: j+=1
  phrase=words[i:j]
  if any(w in SCALES for w in phrase) or len(phrase)==1:
   value=parse_cardinal(phrase)
   if value is not None: cardinal.add(value)
  i=j
 return digit,cardinal

def self_test():
 tests=[
  ("chaar aath do saath ek nau",482719,"digit"),
  ("aath sau chaar",804,"cardinal"),
  ("do hazaar char sau ninyanve",2499,"cardinal"),
  ("teen hajar char sau ninanve",3499,"cardinal"),
  ("one thousand two hundred and fifty",1250,"cardinal"),
  ("panch hazaar nau sau ninyanve",5999,"cardinal"),
  ("nine eight seven six five four three two one zero",9876543210,"digit")
 ]
 for phrase,target,kind in tests:
  d,c=candidates(phrase); found=d if kind=="digit" else c
  if target not in found: raise RuntimeError(f"number parser test failed: {phrase}: {found}, expected {target}")

def main():
 p=argparse.ArgumentParser()
 p.add_argument("--predictions",required=True); p.add_argument("--slots",required=True); p.add_argument("--output-dir",required=True)
 a=p.parse_args(); self_test()
 slots=json.loads(Path(a.slots).read_text(encoding="utf-8")); by_case=defaultdict(list)
 for slot in slots: by_case[slot["case_id"]].append(slot)
 with Path(a.predictions).open(encoding="utf-8",newline="") as f: rows=list(csv.DictReader(f))
 out=Path(a.output_dir); out.mkdir(parents=True,exist_ok=True)
 details=[]; totals=defaultdict(lambda:[0,0]); types=defaultdict(lambda:[0,0])
 for row in rows:
  d,c=candidates(row["prediction"])
  for slot in by_case.get(row["case_id"],[]):
   target=int(slot["value"]); pool=d if slot["kind"]=="digit_sequence" else d|c
   hit=target in pool; key=(row["model"],row["condition"]); totals[key][0]+=int(hit); totals[key][1]+=1
   tkey=(row["model"],row["condition"],slot["kind"]); types[tkey][0]+=int(hit); types[tkey][1]+=1
   details.append({"case_id":slot["case_id"],"slot":slot["slot"],"kind":slot["kind"],"target":slot["value"],
    "model":row["model"],"condition":row["condition"],"prediction":row["prediction"],
    "digit_candidates":"|".join(map(str,sorted(d))),"cardinal_candidates":"|".join(map(str,sorted(c))),
    "exact_candidate_match":hit})
 with (out/"numeric_slot_detail.csv").open("w",encoding="utf-8",newline="") as f:
  w=csv.DictWriter(f,fieldnames=list(details[0])); w.writeheader(); w.writerows(details)
 summary={"metric":"exact numeric-slot candidate match",
  "normalizer":"Literal digits; Hindi/ITRANS and English digit sequences; selected English/Hindi cardinal numbers.",
  "limitations":["Heuristic, not validated semantic slot extraction.",
   "A candidate anywhere in a transcript can match a slot; field association is not assessed.",
   "Unrecognized pronunciations count as misses and require manual audio review.",
   "Only manually annotated numeric slots are included."],
  "results":[{"model":k[0],"condition":k[1],"hits":v[0],"total":v[1],"recall":v[0]/v[1]} for k,v in sorted(totals.items())],
  "by_kind":[{"model":k[0],"condition":k[1],"kind":k[2],"hits":v[0],"total":v[1],"recall":v[0]/v[1]} for k,v in sorted(types.items())]}
 (out/"numeric_slot_summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=="__main__": main()
