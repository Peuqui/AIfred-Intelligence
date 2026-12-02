# AIfred Intelligence - the plugins' own installation parts (sourced, needs PROJECT_DIR).
#
# Sourced by setup-python.sh and install-all.sh. Every plugin brings its installation in its folder
# (aifred/plugins/<kind>/<plugin>/): requirements.txt and requirements-nodeps.txt (Python packages, the
# latter installed last without their dependency lists) and install.sh (system packages, services, checks;
# sourced by install-all.sh). The installer installs every plugin; switching one off is the Plugin
# Manager's job.

# plugin_files <name> — the path of every plugin's file of that name, one per line, in a fixed order (the
# plugin's folder path, byte-wise sorted: channels before tools, then by name).
plugin_files() {
    local name="$1"
    find "$PROJECT_DIR/aifred/plugins" -mindepth 3 -maxdepth 3 -type f -name "$name" | LC_ALL=C sort
}
