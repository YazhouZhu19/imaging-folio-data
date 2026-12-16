// Historical reviews have their own fixed date. A new offline analysis should
// include the entire current input, independently of when the export is run.
export function inputSnapshotDay(collectedAt: string, signalsGeneratedAt: string) {
  return new Date(Math.max(Date.parse(collectedAt), Date.parse(signalsGeneratedAt)))
    .toISOString()
    .slice(0, 10);
}
