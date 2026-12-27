export function unpaidDueLabel(dueDate: string | null, balanceMinor: number, asOf?: string) {
  if (!dueDate || !asOf || balanceMinor <= 0 || dueDate > asOf) return undefined;
  return dueDate === asOf ? "Due today · Unpaid" : "Overdue · Unpaid";
}
