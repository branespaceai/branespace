"""Oracle statistics joins preserve whole identities and one count per attempted call.

The started-call prefix is only a candidate join key. Full CLOB equality still
decides identity, including long strings and collisions. This lets Oracle join
the small candidate sets instead of comparing every intent with every start.
"""

from branespace.data_layer.oracle.database.event_queries import EXECUTION_LOOKUPS

_JOB_LOCATOR = EXECUTION_LOOKUPS["job_id"].replace("payload_json", "i.payload_json")

AGENT_RUN_CTES = (
    "\n"
    "requested AS (\n"
    "    SELECT * FROM JSON_TABLE(:usage_requested,'$[*]' COLUMNS (\n"
    "        root_index FOR ORDINALITY, root_id CLOB PATH '$.root_id',\n"
    "        job_id CLOB PATH '$.job_id',run_id CLOB PATH '$.run_id'))\n"
    "), calls AS (\n"
    "    SELECT /*+ LEADING(r i) USE_NL(i) INDEX(i events_job_identity) */ r.root_index, i.sequence,\n"
    "        JSON_VALUE(i.payload_json,'$.child_model_invocation_id.stringOnly()' RETURNING CLOB) AS "
    "child_id,\n"
    "        JSON_VALUE(i.payload_json,'$.model_provider_id.stringOnly()' RETURNING CLOB) AS "
    "provider_id,\n"
    "        JSON_VALUE(i.payload_json,'$.model_provider_plugin_id.stringOnly()' RETURNING CLOB) AS "
    "provider_plugin_id\n"
    "    FROM requested r JOIN events i\n"
    "      ON (" + _JOB_LOCATOR + ") IN (TO_CHAR(SUBSTR(r.job_id,1,512)), '?')\n"
    "      AND DBMS_LOB.COMPARE(JSON_VALUE(i.payload_json,'$.job_id.stringOnly()' RETURNING "
    "CLOB),r.job_id)=0\n"
    "    WHERE ((i.event_type = 'kernel.agent.move.model_inference.intent_recorded' AND i.source = "
    "'kernel.agent.runtime') OR (i.event_type = 'kernel.context.summary.requested' AND i.source = "
    "'kernel.context'))\n"
    "      AND DBMS_LOB.COMPARE(JSON_VALUE(i.payload_json,'$.run_id.stringOnly()' RETURNING "
    "CLOB),r.run_id)=0\n"
    "      AND DBMS_LOB.COMPARE(COALESCE(\n"
    "        JSON_VALUE(i.payload_json,'$.agent_run_invocation_id.stringOnly()' RETURNING CLOB),\n"
    "        JSON_VALUE(i.payload_json,'$.invocation_id.stringOnly()' RETURNING CLOB)),r.root_id)=0\n"
    "      AND EXISTS (SELECT 1 FROM events s\n"
    "        WHERE s.event_type='kernel.model.invocation.started' AND "
    "s.source='kernel.model.invocation'\n"
    "          AND COALESCE(DBMS_LOB.SUBSTR(JSON_VALUE(s.payload_json,"
    "'$.invocation_id.stringOnly()' RETURNING CLOB),128,1),'?')=\n"
    "              COALESCE(DBMS_LOB.SUBSTR(JSON_VALUE(i.payload_json,"
    "'$.child_model_invocation_id.stringOnly()' RETURNING CLOB),128,1),'?')\n"
    "          AND DBMS_LOB.COMPARE(JSON_VALUE(s.payload_json,'$.invocation_id.stringOnly()' "
    "RETURNING CLOB),\n"
    "              JSON_VALUE(i.payload_json,'$.child_model_invocation_id.stringOnly()' RETURNING "
    "CLOB))=0\n"
    "          AND DBMS_LOB.COMPARE(JSON_VALUE(s.payload_json,'$.selected_provider_id.stringOnly()' "
    "RETURNING CLOB),\n"
    "              JSON_VALUE(i.payload_json,'$.model_provider_id.stringOnly()' RETURNING CLOB))=0\n"
    "          AND "
    "DBMS_LOB.COMPARE(JSON_VALUE(s.payload_json,'$.selected_provider_plugin_id.stringOnly()' "
    "RETURNING CLOB),\n"
    "              JSON_VALUE(i.payload_json,'$.model_provider_plugin_id.stringOnly()' RETURNING "
    "CLOB))=0)\n"
    "), children AS (\n"
    "    SELECT c.* FROM calls c WHERE NOT EXISTS (\n"
    "        SELECT 1 FROM calls earlier WHERE earlier.root_index=c.root_index AND "
    "earlier.sequence<c.sequence\n"
    "          AND DBMS_LOB.COMPARE(earlier.child_id,c.child_id)=0)\n"
    "), per_call AS (\n"
    "    SELECT /*+ LEADING(c) USE_NL(o e input_value output_value) INDEX(o) INDEX(e) */ "
    "c.root_index, input_value.value AS input_tokens, output_value.value AS output_tokens\n"
    "    FROM children c LEFT JOIN native_stat_observations o ON "
    "o.invocation_id=DBMS_LOB.SUBSTR(c.child_id,255,1) AND "
    "DBMS_LOB.COMPARE(o.invocation_id,c.child_id)=0\n"
    "    LEFT JOIN events e ON e.id=o.source_event_id AND "
    "e.event_type='kernel.native_stats.recorded'\n"
    "      AND e.source='kernel.native_stats'\n"
    "      AND JSON_VALUE(e.payload_json,'$.capability_name.stringOnly()')='model.infer'\n"
    "      AND EXISTS (SELECT 1 FROM calls proof WHERE proof.root_index=c.root_index\n"
    "        AND DBMS_LOB.COMPARE(proof.child_id,c.child_id)=0\n"
    "        AND DBMS_LOB.COMPARE(JSON_VALUE(e.payload_json,'$.provider_id.stringOnly()' RETURNING "
    "CLOB),proof.provider_id)=0\n"
    "        AND DBMS_LOB.COMPARE(JSON_VALUE(e.payload_json,'$.provider_plugin_id.stringOnly()' "
    "RETURNING CLOB),\n"
    "            proof.provider_plugin_id)=0)\n"
    "    LEFT JOIN native_stat_values input_value ON input_value.source_event_id=e.id AND "
    "input_value.metric_id=:input_metric\n"
    "    LEFT JOIN native_stat_values output_value ON output_value.source_event_id=e.id\n"
    "      AND output_value.metric_id=:output_metric\n"
    ")\n"
)
AGENT_RUN_TOTALS = (
    "SELECT root_index,SUM(input_tokens) AS input_tokens,SUM(output_tokens) AS output_tokens,\n"
    "    COUNT(*) AS attempted_calls,\n"
    "    SUM(CASE WHEN input_tokens IS NOT NULL OR output_tokens IS NOT NULL THEN 1 ELSE 0 END) AS "
    "reported_calls,\n"
    "    SUM(CASE WHEN input_tokens IS NULL OR output_tokens IS NULL THEN 1 ELSE 0 END) AS "
    "incomplete_calls\n"
    "FROM per_call GROUP BY root_index\n"
)

AGENT_RUN_QUERY = "WITH " + AGENT_RUN_CTES + AGENT_RUN_TOTALS

_VALUES_FILTER = """
FROM native_stat_values v JOIN events e ON e.id=v.source_event_id
WHERE e.event_type='kernel.native_stats.recorded' AND e.source='kernel.native_stats'
  AND EXISTS (SELECT 1 FROM JSON_TABLE(:metrics,'$[*]' COLUMNS(value CLOB PATH '$')) metric
              WHERE DBMS_LOB.COMPARE(v.metric_id,metric.value)=0)
  AND e.created_at>=:start_day AND e.created_at<:end_day
"""

DAILY_VALUES = (
    "SELECT SUBSTR(e.created_at,1,10) AS day,v.metric_id,SUM(v.value) AS value "
    + _VALUES_FILTER
    + " GROUP BY SUBSTR(e.created_at,1,10),v.metric_id"
)

DAILY_REPORTED = (
    "SELECT SUBSTR(e.created_at,1,10) AS day,COUNT(DISTINCT v.source_event_id) AS count "
    + _VALUES_FILTER
    + " GROUP BY SUBSTR(e.created_at,1,10)"
)

DAILY_INCOMPLETE = """
WITH requested AS (
    SELECT e.sequence,SUBSTR(e.created_at,1,10) AS day,
        JSON_VALUE(e.payload_json,'$.invocation_id.stringOnly()' RETURNING CLOB) AS invocation_id
    FROM events e WHERE e.created_at>=:start_day AND e.created_at<:end_day
      AND EXISTS (SELECT 1 FROM JSON_TABLE(:sources,'$[*]'
        COLUMNS(kind CLOB PATH '$.kind',source_name CLOB PATH '$.source')) s
        WHERE DBMS_LOB.COMPARE(e.event_type,s.kind)=0 AND DBMS_LOB.COMPARE(e.source,s.source_name)=0)
), missing AS (
    SELECT r.* FROM requested r WHERE r.invocation_id IS NOT NULL AND
      (SELECT COUNT(*) FROM native_stat_observations o
       JOIN native_stat_values v ON v.source_event_id=o.source_event_id
       WHERE o.invocation_id=DBMS_LOB.SUBSTR(r.invocation_id,255,1)
         AND DBMS_LOB.COMPARE(o.invocation_id,r.invocation_id)=0
         AND EXISTS (SELECT 1 FROM JSON_TABLE(:metrics,'$[*]' COLUMNS(value CLOB PATH '$')) metric
                     WHERE DBMS_LOB.COMPARE(v.metric_id,metric.value)=0)) < :metric_count
)
SELECT m.day,COUNT(*) AS count FROM missing m WHERE NOT EXISTS (
    SELECT 1 FROM missing earlier WHERE earlier.day=m.day AND earlier.sequence<m.sequence
      AND DBMS_LOB.COMPARE(earlier.invocation_id,m.invocation_id)=0)
GROUP BY m.day
"""
