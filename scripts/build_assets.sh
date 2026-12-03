#!/usr/bin/env bash
# Rebuild the minified CSS/JS served in production.
# Edit the readable sources (main.css, main.js, validate.js, purecounter_vanilla.js),
# run this script, and commit the generated *.min.* files.
set -euo pipefail
cd "$(dirname "$0")/../core/staticfiles/assets"

npx --yes terser js/main.js -c -m -o js/main.min.js
npx --yes terser vendor/php-email-form/validate.js -c -m -o vendor/php-email-form/validate.min.js
npx --yes terser vendor/purecounter/purecounter_vanilla.js -c -m --comments '/^!/' -o vendor/purecounter/purecounter_vanilla.min.js
npx --yes clean-css-cli -O2 -o css/main.min.css css/main.css
npx --yes clean-css-cli -O2 -o vendor/drift-zoom/drift-basic.min.css vendor/drift-zoom/drift-basic.css

echo "Done. Bump the ?v= query in templates/base.html so browsers fetch the new files."
