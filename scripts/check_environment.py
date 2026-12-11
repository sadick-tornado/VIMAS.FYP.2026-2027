"""Report actual local prerequisites without modifying user data."""
import os, shutil, sys
from pathlib import Path
try:
    import sysconfig
except ImportError: pass
root=Path(__file__).resolve().parents[1]
print(f"Python: {sys.version.split()[0]} (required >=3.10)")
print(f"Node: {shutil.which('node') or 'not found'}")
print(f"npm: {shutil.which('npm') or 'not found'}")
print(f"FFmpeg: {shutil.which('ffmpeg') or 'not found (required for video analysis)'}")
print(f"FFprobe: {shutil.which('ffprobe') or 'not found (required for video analysis)'}")
print(f"PostgreSQL URL configured: {'yes' if os.getenv('DATABASE_URL') else 'see .env (not loaded by this standalone check)'}")
print(f".env present: {(root/'.env').exists()}")
try:
 import cv2; print(f"OpenCV: {cv2.__version__}")
except ImportError: print("OpenCV: not installed in current Python environment")
try:
 import ultralytics; print(f"Ultralytics: {ultralytics.__version__}")
except ImportError: print("Ultralytics: not installed (YOLO inference unavailable until installed)")
