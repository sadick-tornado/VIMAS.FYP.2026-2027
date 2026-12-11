"""Deterministic rule evaluation over real detector outputs."""
from dataclasses import dataclass
from datetime import datetime, time
from math import hypot
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

@dataclass(frozen=True)
class RuleTrigger:
    rule_id: str
    rule_name: str
    camera_id: str
    object_class: str
    confidence: float
    explanation: str
    severity: str
    tracking_id: str | None = None

class RuleEngine:
    """Evaluate normalized detections against enabled rules and normalized polygons."""
    def __init__(self):
        self._last_trigger: dict[tuple[str,str,str], datetime] = {}
        self._previous_centers: dict[tuple[str,str], tuple[float,float]] = {}

    @staticmethod
    def centroid(box: dict[str, Any]) -> tuple[float,float]:
        x1,y1,x2,y2=(float(box[k]) for k in ("x1","y1","x2","y2"))
        return ((x1+x2)/2,(y1+y2)/2)

    @staticmethod
    def contains(point: tuple[float,float], polygon: list[list[float]] | list[tuple[float,float]]) -> bool:
        x,y=point; inside=False
        if len(polygon)<3:return False
        j=len(polygon)-1
        for i in range(len(polygon)):
            xi,yi=polygon[i]; xj,yj=polygon[j]
            if ((yi>y)!=(yj>y)) and x < (xj-xi)*(y-yi)/(yj-yi+1e-15)+xi:inside=not inside
            j=i
        return inside

    @staticmethod
    def schedule_active(schedule: dict | None, at: datetime) -> bool:
        if not schedule:return True
        try: local=at.astimezone(ZoneInfo(schedule.get("timezone","UTC")))
        except (ZoneInfoNotFoundError,ValueError):return False
        days=schedule.get("days")
        if days is not None and local.weekday() not in days:return False
        start=schedule.get("start_time"); end=schedule.get("end_time")
        if not start or not end:return True
        try: current=local.time().replace(tzinfo=None); begins=time.fromisoformat(start); finishes=time.fromisoformat(end)
        except ValueError:return False
        return begins<=current<=finishes if begins<=finishes else current>=begins or current<=finishes

    def evaluate(self, camera_id: str, detections: list[dict], rules: list[dict], zones: list[dict], at: datetime | None = None) -> list[RuleTrigger]:
        now=at or datetime.now().astimezone(); output=[]
        zone_by_id={z.get("id"):z for z in zones if z.get("enabled",True)}
        for rule in rules:
            if not rule.get("enabled",True):continue
            cameras=rule.get("camera_ids") or []
            if cameras and camera_id not in cameras:continue
            if not self.schedule_active(rule.get("schedule"),now):continue
            conditions=rule.get("conditions") or {}; rule_type=rule.get("rule_type")
            target_classes={str(x).lower() for x in rule.get("target_classes") or []}
            min_confidence=float(conditions.get("min_confidence",0))
            relevant=[d for d in detections if float(d.get("confidence",0))>=min_confidence and (rule_type=="proximity" or not target_classes or str(d.get("class_name","")).lower() in target_classes)]
            zone=zone_by_id.get(rule.get("zone_id")) if rule.get("zone_id") else None
            matches: list[tuple[dict,str|None]]=[]
            if rule_type=="proximity":
                class_a=str(conditions.get("class_a") or next(iter(target_classes),"")).lower()
                class_b=str(conditions.get("class_b","")).lower()
                try:threshold=float(conditions.get("distance_threshold",.05))
                except (TypeError,ValueError):continue
                if not class_a or not class_b or threshold<0:continue
                others=[d for d in relevant if str(d.get("class_name","")).lower()==class_b]
                for det in relevant:
                    if str(det.get("class_name","")).lower()!=class_a:continue
                    center=self.centroid(det["bbox"])
                    for other in others:
                        other_center=self.centroid(other["bbox"])
                        if hypot(center[0]-other_center[0],center[1]-other_center[1])<=threshold:
                            matches.append((det,f"{class_a} and {class_b} detected within configured normalized distance {threshold:g}"));break
            else:
                matches=[(d,None) for d in relevant]

            for det,pair_explanation in matches:
                center=self.centroid(det["bbox"]); track=str(det.get("tracking_id") or "untracked")
                applies=True; explanation=pair_explanation or f"{det.get('class_name','object')} detected"
                if rule_type in {"restricted_zone","object_presence","proximity"} and zone:
                    applies=self.contains(center,zone.get("polygon",[]))
                    explanation=f"{explanation} in zone '{zone.get('name','unnamed')}'"
                elif rule_type=="line_crossing":
                    line=conditions.get("line"); applies=bool(line and track!="untracked")
                    if applies:
                        old=self._previous_centers.get((camera_id,track)); a,b=line
                        if old is None:applies=False
                        else:
                            side_before=(b[0]-a[0])*(old[1]-a[1])-(b[1]-a[1])*(old[0]-a[0])
                            side_now=(b[0]-a[0])*(center[1]-a[1])-(b[1]-a[1])*(center[0]-a[0])
                            applies=side_before*side_now<0
                        self._previous_centers[(camera_id,track)]=center
                        explanation="Tracked object crossed configured line"
                if not applies:continue
                key=(str(rule.get("id")),camera_id,track)
                cooldown=int(rule.get("cooldown_seconds",60));last=self._last_trigger.get(key)
                if last and (now-last).total_seconds()<cooldown:continue
                self._last_trigger[key]=now
                output.append(RuleTrigger(rule_id=str(rule.get("id")),rule_name=rule.get("name","Monitoring rule"),camera_id=camera_id,object_class=str(det.get("class_name","unknown")),confidence=float(det.get("confidence",0)),explanation=explanation,severity=rule.get("severity","attention"),tracking_id=det.get("tracking_id")))
        return output
