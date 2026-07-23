import type { AuditEntry } from "./types.js";

export class AuditLog {
  private readonly entries: AuditEntry[] = [];

  constructor(private readonly maxEntries = 200) {}

  record(entry: Omit<AuditEntry, "timestamp">): void {
    this.entries.push({ timestamp: new Date().toISOString(), ...entry });
    if (this.entries.length > this.maxEntries) {
      this.entries.splice(0, this.entries.length - this.maxEntries);
    }
  }

  list(): readonly AuditEntry[] {
    return this.entries;
  }

  summary(): string[] {
    const phases = new Map<string, number>();
    for (const entry of this.entries) phases.set(entry.phase, (phases.get(entry.phase) ?? 0) + 1);
    return [
      `events=${this.entries.length}`,
      ...[...phases].map(([phase, count]) => `${phase}=${count}`),
    ];
  }
}
