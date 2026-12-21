export function meetingParticipants(meeting, users = []) {
  const invited = Array.isArray(meeting?.participant_user_ids) ? new Set(meeting.participant_user_ids.map(Number)) : null;
  return users.filter((user) => user.active !== 0 && (!invited || invited.has(Number(user.id))));
}

// Attendance, participant lists and meeting status belong to the team that
// scheduled the meeting, even if another team can see the agenda.
export function isLocalMeeting(meeting, organization) {
  return Boolean(meeting && !meeting.inherited && meeting.org_unit_id != null
    && Number(meeting.org_unit_id) === Number(organization?.selected?.id));
}
