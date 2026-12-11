"""Lightweight class-aware centroid tracker with temporary track identifiers."""
from math import hypot
from time import monotonic

class CentroidTracker:
    def __init__(self,max_distance:float=.10,max_age_seconds:float=2.5,id_prefix:str="t"):
        self.max_distance=max_distance;self.max_age_seconds=max_age_seconds;self.id_prefix=id_prefix;self._next=1;self._tracks={}
    def update(self,detections:list[dict],now:float|None=None)->list[dict]:
        t=monotonic() if now is None else now
        self._tracks={key:value for key,value in self._tracks.items() if t-value["time"]<=self.max_age_seconds}
        available=set(self._tracks);result=[]
        for item in detections:
            b=item["bbox"];cx=(b["x1"]+b["x2"])/2;cy=(b["y1"]+b["y2"])/2
            choices=[(hypot(cx-self._tracks[k]["x"],cy-self._tracks[k]["y"]),k) for k in available if self._tracks[k]["class"]==item["class_name"]]
            choices=[x for x in choices if x[0]<=self.max_distance]
            if choices:
                _,track_id=min(choices);available.remove(track_id)
            else:
                track_id=f"{self.id_prefix}{self._next}";self._next+=1
            self._tracks[track_id]={"x":cx,"y":cy,"class":item["class_name"],"time":t}
            result.append({**item,"tracking_id":track_id})
        return result
