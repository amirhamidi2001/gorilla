# Use an official Python runtime as a parent image
FROM python:3.10

# Set the working directory in the container
WORKDIR /usr/src/app/core

# System libraries for WeasyPrint (plan PDFs): pango/harfbuzz shape the Persian text.
# The Vazirmatn font itself is bundled in staticfiles/plans/fonts/; fonts-dejavu-core is
# only a fallback. poppler-utils (pdftoppm) is optional: it lets you render a PDF to PNG
# to inspect it by eye. See deploy/PLANS_PDF.md.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# Copy the requirements file and install dependencies
COPY requirements.txt ./
RUN python -m pip install --upgrade pip
RUN python -m pip install -r requirements.txt

# Copy the project directory contents into the container
COPY . .

# Expose the port the app runs on
EXPOSE 8000

# Define environment variable
ENV PYTHONUNBUFFERED=1

# Run the Django development server
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]