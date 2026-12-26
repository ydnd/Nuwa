"""Adaptive text recognition. Detection, orientation and cell recovery stay on the normal path."""
import re
import numpy as np

def needs_check(text,confidence):
    return (not text or not np.isfinite(confidence) or confidence<.92 or
            bool(re.search(r'[0-9０-９￥¥$%％|丨│｜]',text)) or
            (len(text)<=3 and confidence<.97))

class RoutedRecognition:
    def __init__(self,fast,accurate):
        self.fast=fast
        self.accurate=accurate
        self.total=0
        self.checked=0

    def __call__(self,images,return_word_box=False):
        if return_word_box or not isinstance(images,list) or not images:
            return self.accurate(images,return_word_box)
        guesses,elapsed=self.fast(images,False)
        if len(guesses)!=len(images):
            return self.accurate(images,False)
        ids=[i for i,(text,confidence,*_) in enumerate(guesses) if needs_check(text,confidence)]
        self.total+=len(images)
        self.checked+=len(ids)
        if not ids:
            return guesses,elapsed
        checks,extra=self.accurate([images[i] for i in ids],False)
        if len(checks)!=len(ids):
            return self.accurate(images,False)
        results=list(guesses)
        for i,result in zip(ids,checks):
            results[i]=result
        return results,elapsed+extra

def load_fast(file):
    # Use only the second recognizer, never a second detector or orientation model.
    from .inference import private_runtime
    private_runtime()
    from rapidocr_onnxruntime.main import DEFAULT_CFG_PATH,UpdateParameters,read_yaml,update_model_path,TextRecognizer
    config=update_model_path(read_yaml(DEFAULT_CFG_PATH))
    config=UpdateParameters()(config,rec_model_path=str(file.resolve()),intra_op_num_threads=3,inter_op_num_threads=1)
    return TextRecognizer(config['Rec'])
