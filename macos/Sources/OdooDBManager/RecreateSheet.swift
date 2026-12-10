import SwiftUI

/// The database the "Recreate in Another Version" sheet is for.
struct RecreateTarget: Identifiable {
    var db: String
    var series: String?
    var id: String { db }
}

/// Drops a database and creates it again empty on another branch (`odoodb reset <db> --yes -b <branch>`):
/// same name, addons path and port, its launch script moved to that branch.
struct RecreateSheet: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    let target: RecreateTarget

    @ViewState private var branch = ""
    @ViewState private var branches: [String] = []
    @ViewState private var remoteOnly: Set<String> = []
    @ViewState private var sameModules = false

    private var current: String { (target.series ?? "").replacingOccurrences(of: "~", with: "-") }
    private var valid: Bool { !branch.isEmpty && branch != current }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Recreate \(target.db) in Another Version").font(.title2.weight(.semibold))
                    Text("Same as `odoodb reset \(target.db) --yes -b <branch>`.").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
            }
            .padding([.horizontal, .top], 20)

            Form {
                Section {
                    if !current.isEmpty { LabeledContent("Current version", value: current) }
                    Picker("New branch", selection: $branch) {
                        if branches.isEmpty { Text(branch.isEmpty ? "Loading…" : branch).tag(branch) }
                        ForEach(branches, id: \.self) { b in
                            Text(remoteOnly.contains(b) ? "\(b) — from GitHub" : b).tag(b)
                        }
                    }
                    Picker("Modules", selection: $sameModules) {
                        Text("The ones it was created with").tag(false)
                        Text("The ones installed now").tag(true)
                    }
                } footer: {
                    Text("The database and its filestore are dropped (all data is lost), then \(target.db) is created "
                         + "again empty on this branch with the same name, addons and port, and started. Core and "
                         + "enterprise switch to the branch.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .formStyle(.grouped)

            HStack {
                Spacer()
                Button("Cancel") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button("Recreate") {
                    let db = target.db, b = branch, same = sameModules
                    dismiss()
                    Task { await store.reset(db, sameModules: same, branch: b) }
                }
                .buttonStyle(.borderedProminent)
                .tint(.red)
                .keyboardShortcut(.defaultAction)
                .disabled(!valid)
            }
            .padding(20)
        }
        .frame(width: 520)
        .task {
            if let res = try? await CLI.json(BranchesResponse.self, ["branches"]) {
                branches = res.branches
                if branch.isEmpty { branch = res.branches.first { $0 != current } ?? "" }
            }
            if let res = try? await CLI.json(BranchesResponse.self, ["branches", "--remote"]) {
                remoteOnly = Set(res.remoteOnly ?? [])
                branches = res.branches
            }
        }
    }
}
