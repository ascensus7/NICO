# Проверенное окружение

Версия 3.0 обновлена 04.11.2026: Python 3.11.9; faster-whisper 1.2.1, CTranslate2 4.8.5, PySerial 3.5, PyGrabber 0.2; локальные YOLO11n ONNX и Whisper small. Оба проверенных тракта CPU. Editable-пакет 3.0.0, 78 тестов и pip check PASS; актуальный Windows snapshot — requirements-windows.lock.txt. Автономный запуск и оставшиеся аппаратные проверки описаны в README.md и docs/validation-v3.md. Сведения ниже относятся к истории предыдущих версий.

Версия 2.0 проверена 28–29.10.2026 в том же Python 3.11.9. Editable-пакет обновлён до nico-guess-object 2.0.0; установлен yourdfpy 0.0.60. Transformers/PyTorch/ONNX/OpenCV сохранены. Пройдены `pip check`, компиляция и 57 тестов с desktop UI. Актуальный Windows snapshot — requirements-windows.lock.txt; THRISS-проба — artifacts/thriss-probe.json. Физический NICO, online Google ASR и Linux/fish не испытаны. Ниже сохранена история подготовки окружения; старые числа тестов и предупреждения не заменяют текущий docs/validation-v2.md.

Обновлено 14.10.2026: добавлены Transformers 4.57.3, huggingface-hub 0.36.2, tokenizers 0.22.2, safetensors 0.8.0 и закреплённый Grounding DINO Tiny. Локальный eSpeak NG 1.52.0 извлечён из официального MSI в `assets/speech/eSpeak NG` и используется для словацкого WAV + winsound. Отсутствие системного SK-голоса в таблице ниже больше не мешает озвучке. Lock обновлён под текущие пакеты; физический NICO и Linux по-прежнему не проверены.

Дата: 07.10.2026. Windows x64, Python 3.11.9; venv `C:\Users\Gridline\Envs\thriss311`. Старый `thriss` с Python 3.14 не менялся. Его ошибка PyAudio возникала при сборке из исходников; в Python 3.11 установлен готовый Windows wheel PyAudio 0.2.14.

| Компонент | Проверенная версия / устройство |
|---|---|
| NumPy | 2.4.6 |
| OpenCV contrib | 4.14.0.94; единственный пакет, предоставляющий cv2 |
| ONNX Runtime | 1.30.0, CPUExecutionProvider |
| PyTorch / TorchVision | 2.14.1+cpu / 0.29.1+cpu |
| PyAudio / SpeechRecognition | 0.2.14 / 3.17.0 |
| pyttsx3 / Pillow | 2.99 / 12.3.0 |
| THRISS | commit `9ee70e9ee7a83507bc32c7bea6b65222ad412495` |
| Камера | индекс 0, HD User Facing, кадр 640×480 BGR |
| Микрофон | Realtek array, проверено открытие устройства |
| Системная речь | Irina RU, Zira EN, David EN; словацкого голоса нет |
| GPU | RTX 3060 Laptop; текущая игра и training smoke используют CPU |

`requirements-windows.lock.txt` — полный snapshot общего окружения THRISS + игра, без абсолютной ссылки на editable install. Включает зависимости симулятора и Windows-пакеты. Для другого Windows x64 с Python 3.11:

```bat
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-windows.lock.txt
.venv\Scripts\python -m pip install -e .
.venv\Scripts\python -m nico_game.app --mode demo --no-audio
```

Это инструкция воспроизведения snapshot; чистая переустановка всего окружения на другом компьютере пока не проверялась. Для Linux устанавливайте зависимости из pyproject.toml и используйте fish-инструкцию в README, не Windows lock. OpenCV 5 не применяется: ранее проверка THRISS выявила несовместимость его KalmanFilter с ожидаемым кодом.

Веса CLIP и ресурсы симулятора используются из соседней папки `../THRISS/project`. При переносе сохраняйте структуру `outputs/THRISS` + `outputs/nico-guess-object` либо настройте пути в `configs/app.json`; `tools/prepare_models.py` загружает CLIP отдельно. Установка editable важна для фоновых модулей и инструментов в `tools/`.

## Происхождение

- Код THRISS: https://github.com/andylucny/THRISS; локальный LICENSE — CC0 1.0 Universal.
- ONNX CLIP: https://www.agentspace.org/download/clip.zip; tokenizer в THRISS ссылается на https://github.com/openai/CLIP. Лицензия THRISS сама по себе не подтверждает условия перераспространения всех загруженных весов.
- MobileNetV3 Small: TorchVision `IMAGENET1K_V1`, checkpoint базы `mobilenet_v3_small-047dcff4.pth`. Первая training-команда скачивает эти веса; игра на сохранённом checkpoint этого не делает.
- Физический SDK: https://github.com/knowledgetechnologyuhh/NICO-software. В текущем ноутбучном режиме SDK не установлен и не импортируется; совместимость его образа и камеры устанавливается в лаборатории.

Не считайте эти проверки подтверждением связи с конкретным лабораторным NICO. Пример motor profile имеет `approved: false`; реальные параметры отсутствуют.
