
import cv2
import time
from ultralytics import YOLO

# =====================================
# 1. CAU HINH
# =====================================

MODEL_PATH = "yolov8n.pt"
CAMERA_ID = 0

CONFIDENCE = 0.45
IMAGE_SIZE = 416

# Person + cac loai dong vat trong COCO
TARGET_CLASSES = [
    0,              # Person
    14, 15, 16,     # Bird, Cat, Dog
    17, 18, 19,     # Horse, Sheep, Cow
    20, 21, 22, 23  # Elephant, Bear, Zebra, Giraffe
]

# =====================================
# 2. LOAD YOLO
# =====================================

print("Dang tai mo hinh YOLO...")

model = YOLO(MODEL_PATH)

print("YOLO READY!")

# =====================================
# 3. KET NOI CAMERA
# =====================================

print("Dang mo camera...")

cap = cv2.VideoCapture(CAMERA_ID, cv2.CAP_DSHOW)

if not cap.isOpened():
    cap.release()
    cap = cv2.VideoCapture(CAMERA_ID)

if not cap.isOpened():
    raise RuntimeError(
        "Khong mo duoc camera! "
        "Kiem tra camera hoac CAMERA_ID."
    )

cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

print("CAMERA CONNECTED!")

# =====================================
# 4. NHAN DIEN
# =====================================

frame_count = 0
start_time = time.time()

try:
    while True:

        ret, frame = cap.read()

        if not ret:
            print("Khong doc duoc hinh anh!")
            break

        frame_count += 1

        results = model.predict(
            source=frame,
            imgsz=IMAGE_SIZE,
            conf=CONFIDENCE,
            classes=TARGET_CLASSES,
            device="cpu",
            verbose=False
        )

        result = results[0]

        # Ve khung nhan dien
        annotated = result.plot()

        # Dem doi tuong
        person_count = 0
        animal_count = 0

        for box in result.boxes:
            class_id = int(box.cls[0])

            if class_id == 0:
                person_count += 1
            else:
                animal_count += 1

        # FPS
        elapsed = time.time() - start_time
        fps = frame_count / max(elapsed, 0.001)

        cv2.putText(
            annotated,
            f"Person: {person_count}",
            (10, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (0, 255, 0),
            2
        )

        cv2.putText(
            annotated,
            f"Animals: {animal_count}",
            (10, 60),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (0, 255, 255),
            2
        )

        cv2.putText(
            annotated,
            f"FPS: {fps:.1f}",
            (10, 90),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 0),
            2
        )

        cv2.imshow(
            "SMART AI SECURITY - CAMERA TEST",
            annotated
        )

        if frame_count % 30 == 0:
            print(
                f"Person: {person_count} | "
                f"Animals: {animal_count} | "
                f"FPS: {fps:.1f}"
            )

        # Nhan Q de thoat
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

finally:
    cap.release()
    cv2.destroyAllWindows()

    print("CAMERA TEST FINISHED!")
