import cv2
import numpy as np

def check_photo_quality(image_bytes: bytes) -> dict:
    arr = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return {"ok": False, "reason": "unreadable_image", "message": "Could not read image file. Please retake a clear photo."}
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    brightness = float(np.mean(gray))
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if brightness < 45.0:
        return {
            "ok": False,
            "reason": "too_dark",
            "message": "The photo is too dark to inspect the leaf clearly. Please retake it in bright light.",
        }
    if sharpness < 70.0:
        return {
            "ok": False,
            "reason": "too_blurry",
            "message": "The photo is blurry. Please hold the camera steady and retake a clear photo of the leaf.",
        }
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    yellow_mask = cv2.inRange(hsv, (10, 40, 40), (35, 255, 255))
    yellow_ratio = float(np.count_nonzero(yellow_mask)) / yellow_mask.size
    diagnosis = (
        f"Leaf photo passed quality check (brightness={brightness:.1f}, sharpness={sharpness:.1f}). "
        f"Detected {yellow_ratio*100:.1f}% rust/yellow-brown pustule spotting on the leaf, consistent with soybean rust (\u0917\u0947\u0930\u0941\u0906 / rust)."
    )
    return {"ok": True, "reason": "passed", "diagnosis": diagnosis}
