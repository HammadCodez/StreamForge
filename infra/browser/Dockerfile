# Browser test runner: Playwright with Google Chrome. Playwright's bundled Chromium has no
# H.264/AAC decoders, so it cannot play the HLS ladder; Chrome can. Test profile only.
FROM mcr.microsoft.com/playwright/python:v1.65.3-noble
# The image carries the browsers and Python, not the Python package: same version as the image
RUN pip install --no-cache-dir --break-system-packages playwright==1.65.3 \
    && playwright install --with-deps chrome
USER pwuser
WORKDIR /src
