import Foundation

// Mirrors the JSON of `odoodb --json` (snake_case converted to camelCase).

struct DBListResponse: Decodable, Equatable {
    var codeSeries: String
    var reposBranch: String?
    var databases: [DBSummary]
    var running: [RunningProcess]

    private enum CodingKeys: String, CodingKey { case codeSeries, reposBranch, databases, running }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        codeSeries = try c.decode(String.self, forKey: .codeSeries)
        reposBranch = try c.decodeIfPresent(String.self, forKey: .reposBranch)
        running = try c.decode([RunningProcess].self, forKey: .running)
        // Dates are parsed once here: sorting by activity compares them thousands of times.
        databases = try c.decode([DBSummary].self, forKey: .databases).map { db in
            var db = db
            db.lastActivity = [ISO.parse(db.lastLogin), ISO.parse(db.created)].compactMap { $0 }.max()
            return db
        }
    }
}

struct DBSummary: Decodable, Identifiable, Hashable {
    var id: String { name }
    var name: String
    var isOdoo: Bool
    var baseVersion: String?
    var series: String?
    var modulesInstalled: Int?
    var modulesLocked: Int?
    var lastLogin: String?
    var created: String?
    var size: Int64
    var script: String?
    var scriptBranch: String?
    var folder: String?
    var customAddons: [String]
    var running: Bool
    var port: Int
    var url: String
    var matchesCode: Bool?
    /// Running alongside others (free port, maybe a temporary worktree).
    var parallel: ParallelInfo?
    /// Most recent of lastLogin / created, filled by DBListResponse (not in the JSON).
    var lastActivity: Date?
}

struct RunningProcess: Decodable, Identifiable, Hashable {
    var id: String { "\(db)-\(kind)" }
    var pid: Int
    var uptime: Int
    var rss: Int64
    var cpu: Double
    var db: String
    var port: Int
    var kind: String
    var workers: Int
    var mode: String
    var url: String
}

/// A database running alongside others: its port, and the temporary worktree it runs from (if other code).
struct ParallelInfo: Decodable, Hashable {
    var port: Int?
    var pyenv: String
    var coreBranch: String
    var enterpriseBranch: String
    var worktree: String?
    var path: String?
    var host: String
}

/// `odoodb parallel <db>`: how a database would start next to the running ones.
struct ParallelPlan: Decodable {
    var name: String
    var series: String
    var codeSeries: String
    var reposBranch: String?
    var needsWorktree: Bool
    var defaultBranch: String
    var hasEnterprise: Bool
    var port: Int
    var freePort: Int
    var host: String
    var pyenv: String
    var pyenvExists: Bool
    var running: [RunningProcess]
    var worktrees: [String]
}

struct PSResponse: Decodable {
    var running: [RunningProcess]
}

struct DBInfo: Decodable {
    var name: String
    var isOdoo: Bool
    var baseVersion: String?
    var series: String?
    var modulesInstalled: Int?
    var modulesLocked: Int?
    var lastLogin: String?
    var created: String?
    var codeSeries: String
    var reposBranch: String?
    var size: Int64
    var filestore: Filestore
    var script: ScriptInfo?
    var addonsPath: [String]
    var repos: [Repo]
    var running: RunningProcess?
    var port: Int
    var url: String
    var parallel: ParallelInfo?
    var log: LogFile
    var pyenv: String?
    var customModules: [String]
    var moduleCounts: ModuleCounts
    var history: HistorySummary?
    var languages: [Language]?
    var users: Int?
    var company: String?
    var adminLogin: String?
    var baseUrl: String?
    var origin: Origin?
    var issues: [Issue]
    var modules: [Module]?

    struct Filestore: Decodable { var path: String; var exists: Bool; var size: Int64 }
    /// Restored from a dump, anonymized, sanitized (marks odoodb leaves in the database).
    struct Origin: Decodable {
        var dump: String?
        var dumpDate: String?
        var fromDump: Bool
        var anonymized: Bool
        var anonymizedDate: String?
        var sanitized: Bool
        var sanitizedDate: String?
    }
    struct LogFile: Decodable { var path: String; var exists: Bool; var size: Int64 }
}

struct ScriptInfo: Decodable {
    var path: String
    var db: String
    var branch: String
    var addonsPath: [String]
    var installModules: [String]
    var updateModules: [String]
    var updateMode: String
    var port: Int?
    var pyenv: String
    var managed: Bool
    var subdir: String?
}

struct ModuleCounts: Decodable {
    var installed: Int
    var community: Int
    var enterprise: Int
    var custom: Int
    var missing: Int
    var locked: Int
}

struct Language: Decodable, Hashable, Identifiable {
    var id: String { code }
    var code: String
    var name: String
}

struct Repo: Decodable, Identifiable {
    var id: String { path }
    var path: String
    var kind: String
    var exists: Bool
    var git: Bool
    var name: String
    var root: String?
    var commit: String?
    var subject: String?
    var author: String?
    var date: String?
    var branch: String?
    var changes: Int?
    var ahead: Int?
    var behind: Int?
    var remote: String?
    var installedModules: Int?
    var modules: [String]?
}

struct Issue: Decodable, Identifiable, Hashable {
    var id: String
    var severity: String
    var title: String
    var detail: String
    var fix: String?
    var fixLabel: String
}

struct Module: Decodable, Identifiable, Hashable {
    var id: String { name }
    var name: String
    var state: String
    var version: String
    var author: String
    var title: String
    var application: Bool
    var source: String
    var location: String?
}

struct BranchesResponse: Decodable {
    var current: String?
    var codeSeries: String
    var branches: [String]
    /// With `--remote`: branches only on GitHub, fetched when a database uses them.
    var remoteOnly: [String]?
}

struct HistorySummary: Decodable, Hashable {
    var errors: Int
    var warnings: Int
    var lastError: String?
    var last: String?
}

/// `odoodb history <db>`: warnings / errors / tracebacks of the server log, folded.
struct HistoryResponse: Decodable {
    var summary: HistorySummary
    var events: [HistoryEvent]
}

struct HistoryEvent: Decodable, Identifiable, Hashable {
    var id: String
    var level: String
    var logger: String
    var message: String
    var exception: String
    var detail: String
    var count: Int
    var first: String
    var last: String
    var isError: Bool { level == "ERROR" || level == "CRITICAL" }
}

/// `odoodb setup`: what this Mac needs (PostgreSQL, clones, GitHub, Python environments, wkhtmltopdf).
struct SetupResponse: Decodable {
    var items: [SetupItem]
    var blocking: Bool

    var problems: Int { items.filter { $0.status == "error" }.count }
    var warnings: Int { items.filter { $0.status == "warning" }.count }
}

struct SetupItem: Decodable, Identifiable, Hashable {
    var id: String
    var group: String
    var title: String
    /// ok, warning, error, optional
    var status: String
    var detail: String
    var action: String?
    var actionLabel: String
    var blocking: Bool
    var link: String?
    /// Interactive command (sign-in…): run in the built-in terminal instead of `setup --fix`.
    var terminal: String?
    /// Other ways to fix it (Odoo clones: locate an existing copy, clone in GitHub Desktop).
    var alternatives: [SetupAlternative]?
}

struct SetupAlternative: Decodable, Hashable, Identifiable {
    var id: String
    var label: String
    /// `setup --fix <action> --path <folder>` (the folder is asked first).
    var action: String?
    /// Opened instead (GitHub Desktop's clone window, or its download page).
    var url: String?
    /// Where the item expects the clone (said after opening GitHub Desktop).
    var path: String?
}

struct SettingsResponse: Decodable {
    var communityPath: String
    var enterprisePath: String
    var scriptsPaths: [String]
    var pyenvRoot: String
    var pyenvGlobalEnv: String
    var psql: String
    var terminalApp: String
    var defaultPort: Int
    var aiMode: String
    var logsDir: String
    var configFile: String
}

/// Generic result of an action command (start, repair, translate…).
struct ActionResult: Decodable {
    var ok: Bool?
    var name: String?
    var message: String?
    var error: String?
    var hint: String?
    var code: String?
    var url: String?
    var path: String?
    var ready: Bool?
    var alreadyRunning: Bool?
    /// `create --anonymize` / `duplicate --anonymize`: "N contacts anonymized".
    var anonymized: String?
    /// …and the free-text columns that still mention a real name or email (a warning).
    var anonymizeWarning: String?
    var errors: [String]?
    var logTail: [String]?
    /// `repair`: one entry per fix.
    var applied: [AppliedFix]?

    struct AppliedFix: Decodable { var fix: String; var ok: Bool; var message: String }

    /// Why an `ok: false` result failed, when it has no `error`.
    var failureText: String {
        error ?? applied?.filter { !$0.ok }.map(\.message).joined(separator: "\n") ?? message ?? "Failed"
    }
}

enum ISO {
    private static let full: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()
    private static let local: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f
    }()

    static func parse(_ s: String?) -> Date? {
        guard let s, !s.isEmpty else { return nil }
        return full.date(from: s) ?? local.date(from: String(s.prefix(19)))
    }
}
