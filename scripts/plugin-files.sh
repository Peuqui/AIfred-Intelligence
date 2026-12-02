# AIfred Intelligence - the plugins' own installation parts (sourced, needs PROJECT_DIR).
#
# Sourced by setup-python.sh and install-all.sh. Every plugin brings its installation in its folder
# (aifred/plugins/<kind>/<plugin>/): requirements.txt and requirements-nodeps.txt (Python packages, the
# latter installed last without their dependency lists) and install.sh (system packages, services, checks;
# sourced by install-all.sh). The installer installs every plugin; switching one off is the Plugin
# Manager's job.

# plugin_files <name> — the path of every plugin's file of that name, one per line, in a fixed order (the
# plugin's folder path, byte-wise sorted: channels before tools, then by name). A plugin is what the plugin registry
# takes for one (lib/plugin_registry._plugin_dirs): a package folder (__init__.py) under channels/ or tools/ whose
# name does not start with "_".
plugin_files() {
    local name="$1" folder
    for folder in "$PROJECT_DIR"/aifred/plugins/channels/*/ "$PROJECT_DIR"/aifred/plugins/tools/*/; do
        folder="${folder%/}"
        [[ "$(basename "$folder")" == _* ]] && continue
        if [ -f "$folder/__init__.py" ] && [ -f "$folder/$name" ]; then
            echo "$folder/$name"
        fi
    done | LC_ALL=C sort
}
