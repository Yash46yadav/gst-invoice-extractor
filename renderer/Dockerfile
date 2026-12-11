FROM python:3.11-slim
RUN pip install --no-cache-dir "Pillow>=13.0.0,<14" "pypdfium2>=4.30,<6"
WORKDIR /opt/renderer
COPY render.py .
COPY fields.py table_fields.py /usr/local/lib/python3.11/site-packages/
USER 65534:65534
ENTRYPOINT ["python", "-I", "/opt/renderer/render.py"]