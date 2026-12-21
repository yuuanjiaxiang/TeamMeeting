-- The search and the year counters share these visibility rules. Parameters
-- are the visible subtree, ancestors, selected team, permitted modules and type.
WITH visible(id) AS (SELECT value FROM json_each(?1)),
     ancestors(id) AS (SELECT value FROM json_each(?2)),
     allowed(module) AS (SELECT value FROM json_each(?4)),
     archive(type,type_label,id,title,body,date,owner,module) AS (
    SELECT 'meetings','会议',m.id,m.title,coalesce(m.summary,''),m.meeting_date,coalesce(u.display_name,''),'meetings'
    FROM meetings m LEFT JOIN users u ON u.id=m.created_by
    WHERE ?5 IN ('all','meetings') AND 'meetings' IN allowed
      AND (m.org_unit_id IN visible OR m.org_unit_id IN ancestors)
    UNION ALL
    SELECT 'meeting_items','会议议题',i.id,i.title,
           rtrim(coalesce(nullif(i.detail,'')||'；','') || coalesce(nullif(i.minutes,'')||'；','') ||
                 coalesce(nullif(i.open_issues,'')||'；','') || coalesce(i.next_steps,''),'；'),
           m.meeting_date,coalesce(u.display_name,''),'meetings'
    FROM meeting_items i JOIN meetings m ON m.id=i.meeting_id LEFT JOIN users u ON u.id=i.owner_id
    WHERE ?5 IN ('all','meeting_items') AND 'meetings' IN allowed
      AND i.deleted_at IS NULL AND (m.org_unit_id IN visible OR m.org_unit_id IN ancestors)
    UNION ALL
    SELECT 'team_posts','团队讨论',p.id,coalesce(nullif(p.title,''),nullif(p.category,''),'讨论主题'),
           p.content,p.created_at,u.display_name,'members'
    FROM team_posts p JOIN users u ON u.id=p.user_id
    WHERE ?5 IN ('all','team_posts') AND 'members' IN allowed AND p.deleted_at IS NULL
      AND (p.org_unit_id IN visible OR (p.category='announcement' AND p.org_unit_id IN ancestors))
    UNION ALL
    SELECT 'team_replies','团队回复',r.id,'回复',r.content,r.created_at,u.display_name,'members'
    FROM team_post_replies r JOIN team_posts p ON p.id=r.post_id JOIN users u ON u.id=r.user_id
    WHERE ?5 IN ('all','team_replies') AND 'members' IN allowed
      AND p.deleted_at IS NULL AND r.deleted_at IS NULL
      AND (p.org_unit_id IN visible OR (p.category='announcement' AND p.org_unit_id IN ancestors))
    UNION ALL
    SELECT 'moments','团队时刻',m.id,m.title,m.story,m.event_date,u.display_name,'moments'
    FROM team_moments m JOIN users u ON u.id=m.created_by
    WHERE ?5 IN ('all','moments') AND 'moments' IN allowed AND m.deleted_at IS NULL AND m.org_unit_id=?3
    UNION ALL
    SELECT 'morning','早例会事项',i.id,i.title,
           coalesce(nullif(i.detail,'')||CASE WHEN coalesce(i.blocker,'')<>'' THEN '；' ELSE '' END,'') || coalesce(i.blocker,''),
           i.item_date,u.display_name,'morning'
    FROM morning_items i JOIN users u ON u.id=i.owner_id LEFT JOIN user_types t ON t.key=u.user_type
    WHERE ?5 IN ('all','morning') AND 'morning' IN allowed AND i.active=1
      AND coalesce(t.include_in_morning,1)=1 AND u.org_unit_id=?3
)
