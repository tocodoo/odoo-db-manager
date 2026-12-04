import SwiftUI

struct SettingsView: View {
    @Environment(Store.self) private var store
    @ViewState private var s: SettingsResponse?
    @ViewState private var community = ""
    @ViewState private var enterprise = ""
    @ViewState private var scripts = ""
    @ViewState private var pyenvRoot = ""
    @ViewState private var pyenvEnv = ""
    @ViewState private var psql = ""
    @ViewState private var terminal = "Warp"
    @ViewState private var port = "8069"
    @ViewState private var saved = false
    @ViewState private var devTab = 0

    var body: some View {
        TabView(selection: $devTab) {
            SetupView()
                .tabItem { Label("Setup", systemImage: "wrench.and.screwdriver") }.tag(0)

            Form {
                Section("Odoo") {
                    pathField("Community (odoo-bin)", $community, folder: true)
                    pathField("Enterprise", $enterprise, folder: true)
                    pathField("Launch scripts", $scripts, folder: true)
                }
                Section("Runtime") {
                    pathField("pyenv root", $pyenvRoot, folder: true)
                    TextField("Force pyenv env", text: $pyenvEnv, prompt: Text("automatic (odoo-<version>)"))
                    pathField("psql", $psql, folder: false)
                    Picker("External terminal", selection: $terminal) {
                        ForEach(["Warp", "Terminal", "iTerm2"], id: \.self) { Text($0) }
                    }
                    TextField("Default port", text: $port)
                }
                HStack {
                    Spacer()
                    if saved { Label("Saved", systemImage: "checkmark").foregroundStyle(.green).transition(.opacity) }
                    Button("Save") { save() }.keyboardShortcut(.defaultAction)
                }
            }
            .formStyle(.grouped)
            .tabItem { Label("General", systemImage: "gearshape") }.tag(1)
        }
        .frame(width: 640, height: 600)
        .task { await load() }
    }

    private func pathField(_ title: String, _ value: Binding<String>, folder: Bool) -> some View {
        LabeledContent(title) {
            HStack {
                TextField("", text: value).labelsHidden()
                Button("…") {
                    let panel = NSOpenPanel()
                    panel.canChooseDirectories = folder
                    panel.canChooseFiles = !folder
                    if panel.runModal() == .OK, let u = panel.url { value.wrappedValue = u.path }
                }
            }
        }
    }

    private func load() async {
        guard let r = try? await CLI.json(SettingsResponse.self, ["settings"]) else { return }
        s = r
        community = r.communityPath
        enterprise = r.enterprisePath
        scripts = r.scriptsPaths.first ?? ""
        pyenvRoot = r.pyenvRoot
        pyenvEnv = r.pyenvGlobalEnv
        psql = r.psql
        terminal = r.terminalApp
        port = String(r.defaultPort)
    }

    private func save() {
        let sets = [
            "odoo_community_path=\(community)", "odoo_enterprise_path=\(enterprise)", "scripts_paths=\(scripts)",
            "pyenv_root=\(pyenvRoot)", "pyenv_global_env=\(pyenvEnv)", "psql_path=\(psql)",
            "terminal_app=\(terminal)", "odoo_http_port=\(Int(port) ?? 8069)",
        ]
        Task {
            _ = try? await CLI.json(SettingsResponse.self, ["settings", "--set"] + sets)
            withAnimation { saved = true }
            await store.refresh()
            try? await Task.sleep(for: .seconds(2))
            withAnimation { saved = false }
        }
    }
}
