// Search only the records returned for the current team. Never use the
// filtered list as the source of the order sent to /api/members/order.
export function filterMembers(members, query) {
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return members;
  return members.filter(member => {
    const text = [
      member.name, member.account, member.title, member.responsibilities,
      member.expertise, ...(member.tags || []), ...(member.skills || []),
    ].join(" ").toLowerCase();
    return terms.every(term => text.includes(term));
  });
}
