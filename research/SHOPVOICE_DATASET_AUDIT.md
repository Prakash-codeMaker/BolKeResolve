# ShopVoice Lab — Dataset and licence audit

Date checked: 13 December 2026.

## Conversational Hinglish evaluation

**Trelis/CoSHE-500**
- Intended use in this repository: evaluation only, not training.
- Split: `eval`; 500 conversational Hindi-English code-switched clips, mixed-script references.
- Licence: CC-BY-NC-4.0. Non-commercial use only. Do not use the audio in a commercial product, production model training, paid service, or commercial marketing without separate permission.
- Current smoke test uses a shuffled sample of 48 clips, not the full benchmark.
- Source: https://huggingface.co/datasets/Trelis/CoSHE-500

**Original Soket Labs CoSHE-Eval**
- Evaluation dataset for natural Hindi-English code-switched utterances; 1,985 examples, approximately 30 hours, WAV audio and verified transcriptions.
- Licence: CC-BY-NC-4.0.
- The repository uses the Trelis 500-clip derivative only as an evaluation sample.
- Source: https://huggingface.co/datasets/soketlabs/CoSHE-Eval

## Candidate training corpora — not automatically approved

**agarwalayushi/hinglish**
- Dataset card lists CC-BY-4.0, 815,171 clips, 2,264+ hours and 14 public/custom source collections.
- The card says each constituent source retains its own terms. Several source groups are marked "See source"; the card specifically lists Hinglish-ujs and some voice collections with separate terms.
- Decision: do not ingest the entire aggregate into commercial-intended training until every selected source's original permission and attribution terms have been checked. A top-level CC-BY tag does not override upstream restrictions.
- Source: https://huggingface.co/datasets/agarwalayushi/hinglish

**naradatum/hinglish-code-switched-conversations-v1**
- Gated dataset, listed CC-BY-NC-4.0.
- Decision: no access request or use; unsuitable for commercial-intended training under the listed licence.
- Source: https://huggingface.co/datasets/naradatum/hinglish-code-switched-conversations-v1

**fhai50032/asr-en-hi-100h**
- Dataset card lists CC-BY-4.0 for the aggregate and documents component sources including IndicVoices, AMI, People's Speech and VoxPopuli with their respective licences.
- Hindi speech includes Conversation, Extempore and Read scenarios; it is Hindi/English speech, not a dedicated Hinglish conversational corpus.
- Potential training candidate after verifying original source terms, dataset version and train/test exclusions.
- Source: https://huggingface.co/datasets/fhai50032/asr-en-hi-100h

## Model checkpoint

**zindagi-technologies/whisper-small-hindi**
- Model card tags the checkpoint as Apache-2.0 and Whisper-small fine-tuned for Hindi.
- Its repository does not include the Whisper processor configuration file required by Transformers. ShopVoice therefore loads the matching processor from `openai/whisper-small` and the fine-tuned weights from this repository.
- Source: https://huggingface.co/zindagi-technologies/whisper-small-hindi

## Attribution and claims policy

- Cite all upstream data sources used in a model or benchmark release.
- Keep CC-BY-NC benchmark audio out of commercial training and distribution.
- Do not describe a score on 48 CoSHE clips as the official full-benchmark score.
- Do not claim real-world call-centre performance from read-speech or synthetic-noise tests.
- Keep the original unadapted checkpoint baseline beside every adapted-model score.
