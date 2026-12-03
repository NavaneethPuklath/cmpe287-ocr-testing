#!/bin/zsh
# Rebuild the read-only results site and publish it to GitHub Pages (gh-pages branch).
#   scripts/publish_pages.sh
# Live at https://navaneethpuklath.github.io/cmpe287-ocr-testing/
set -e
cd "$(dirname "$0")/.."
.venv/bin/python -W ignore scripts/export_static_site.py --out site
cd site
git init -q -b gh-pages
git add -A
git -c user.name="NavaneethPuklath" -c user.email="165745581+NavaneethPuklath@users.noreply.github.com" \
  commit -q -m "Publish dashboard snapshot from $(git -C .. rev-parse --short HEAD)"
git push -q -f https://github.com/NavaneethPuklath/cmpe287-ocr-testing.git gh-pages
echo "published: https://navaneethpuklath.github.io/cmpe287-ocr-testing/ (live in about a minute)"
