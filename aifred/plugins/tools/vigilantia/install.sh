# shellcheck shell=bash
# Vigilantia's own installation: checks of the face recognition (insightface on onnxruntime, on the GPU when
# there is one) and of the webcam access. Its packages (requirements.txt, requirements-nodeps.txt) came with
# step 2; nothing here installs.
#
# Sourced by scripts/install-all.sh (step 2g) with PLUGIN_DIR set to this folder; uses the installer's helper
# warn_step and its variable PROJECT_DIR. Warnings, no blockers: without a camera or without face recognition
# the plugin is still a legitimate setup.

echo -e "${BLUE}🔎 Verifying the face recognition...${NC}"
warn_step "import insightface (face recognition)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import insightface'" \
    "venv/bin/pip install --no-deps --force-reinstall -r ${PLUGIN_DIR#"$PROJECT_DIR"/}/requirements-nodeps.txt"
warn_step "import onnxruntime (insightface inference backend)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import onnxruntime'" \
    "venv/bin/pip install --no-deps --force-reinstall -r ${PLUGIN_DIR#"$PROJECT_DIR"/}/requirements-nodeps.txt"
# A CPU onnxruntime installed next to onnxruntime-gpu overwrites it — face recognition then silently runs on the CPU.
if command -v nvidia-smi &>/dev/null && nvidia-smi -L &>/dev/null; then
    warn_step "onnxruntime offers CUDA (face recognition on the GPU)" \
        "'$PROJECT_DIR/venv/bin/python' -c 'import onnxruntime as o; assert \"CUDAExecutionProvider\" in o.get_available_providers()'" \
        "venv/bin/pip install --no-deps --force-reinstall -r ${PLUGIN_DIR#"$PROJECT_DIR"/}/requirements-nodeps.txt"
fi
# Webcam access via V4L2 requires the user account to be in the 'video' group. Otherwise opencv can't open
# /dev/video* and the source discovery returns "no devices" despite a connected camera.
warn_step "User in 'video' group (webcam access)" \
    "groups | grep -qw video" \
    "sudo usermod -aG video $USER  → then log out + back in (or 'newgrp video')"
