"""Streamlit local Olist interface; uses the actual Month 3/4 request controller."""
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
os.chdir(ROOT)
import streamlit as st
from psycopg import Error as DatabaseError
from apps.ui.runtime import make_controller
from src.orchestration import ClarificationAnswer
from src.query_intelligence.models import QueryRequest


def artifact(name):
    result=st.session_state.get('result')
    root=st.session_state.get('trace_root')
    if result is None or root is None:
        return None
    path=Path(root)/result.trace_id/name
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None


def render_result(result):
    if result.status=='EXECUTED':
        st.success('Query completed')
    elif result.status in {'SQL_READY','EVIDENCE_READY'}:
        st.success('Checks completed')
    elif result.clarification:
        st.info(result.clarification.instruction)
    else:
        st.error(result.explanation)
    first,second,third=st.columns(3)
    first.metric('Evidence decision',result.eeva_decision.value if result.eeva_decision else 'Not evaluated')
    second.metric('Request status',result.status.replace('_',' ').title())
    third.metric('SQL model calls',result.sql_model_calls)
    st.caption(result.explanation)
    if result.diagnostic:
        st.warning(result.diagnostic.message+' '+result.diagnostic.action)
    if result.execution and result.execution.status=='EXECUTED':
        st.dataframe(list(result.execution.rows),hide_index=True,width='stretch')
        st.caption(str(result.execution.row_count)+' rows returned · query time '+
            format(result.execution.execution_ms,'.2f')+' ms'+
            (' · Result truncated at the configured limit' if result.execution.truncated else ''))
    if result.correction:
        st.subheader('SQL')
        st.code(result.correction.validation.normalized_sql or result.correction.candidate.sql,language='sql')
        st.caption('SQL validation: '+result.correction.validation.status)
    if result.analysis:
        with st.expander('Intent and evidence requirements'):
            st.json(result.analysis.intent.model_dump(mode='json'))
            st.dataframe([{'type':o.evidence_type.value,'target':o.target,'mandatory':o.mandatory,
                'requirement':o.constraint_type} for o in result.analysis.required_evidence_obligations],hide_index=True)
    with st.expander('Evidence and EEVA checks'):
        snapshot=artifact('initial_snapshot.json')
        if snapshot:
            st.json(snapshot)
        root=st.session_state['trace_root']/result.trace_id
        files=sorted(root.glob('eeva_*.json'))
        if files:
            st.json(json.loads(files[-1].read_text(encoding='utf-8')))
    with st.expander('Join plan, SQL diagnostics and repairs'):
        if result.join_plan:
            st.json(result.join_plan.model_dump(mode='json'))
        if result.correction:
            st.json(result.correction.model_dump(mode='json'))
        elif artifact('error.json'):
            st.json(artifact('error.json'))
    with st.expander('Request trace'):
        st.text('Trace ID: '+result.trace_id)
        st.text('Root trace: '+str(result.root_trace_id))
        st.text('Stage: '+result.decision_stage+' · '+', '.join(result.reason_codes))
        if result.parent_trace_id:
            st.text('Continued from: '+result.parent_trace_id)
        st.caption('Request time: '+format(result.elapsed_ms/1000,'.2f')+' seconds')
        st.download_button('Download request result',result.model_dump_json(indent=2),
            file_name='driftsql-'+result.trace_id+'.json',mime='application/json',key='download_result')


def run_action(action):
    with st.status('Checking your request…',expanded=True) as status:
        labels={'QIM_PRECHECK':'Understanding the question','RETRIEVAL':'Retrieving evidence',
            'EEVA':'Checking evidence','JOIN_PLANNING':'Planning joins','SQL_MODEL':'Calling the local SQL model',
            'SQL_GENERATION':'Preparing SQL','SQL_VALIDATION':'Validating SQL','EXECUTION':'Running read-only SQL'}
        def progress(stage,outcome):
            status.write(labels.get(stage,stage)+': '+outcome)
        try:
            result=action(progress)
            st.session_state['result']=result
            status.update(label='Request processed',state='complete',expanded=False)
        except (ValueError,PermissionError,OSError,DatabaseError):
            st.error('Check the connection settings or clarification answer. No new result is available.')
            status.update(label='Request could not be submitted',state='error')


def main():
    st.set_page_config(page_title='DriftSQL',page_icon='🔎',layout='wide')
    st.title('DriftSQL')
    st.caption('Ask about Olist data. Review the evidence, SQL checks and read-only results.')
    with st.sidebar:
        st.subheader('Local PostgreSQL connection')
        st.text_input('Host',value='localhost',key='db_host')
        st.number_input('Port',min_value=1,max_value=65535,value=5432,key='db_port')
        st.text_input('Database',value='driftsql',key='db_database')
        st.text_input('Login user',value='postgres',key='db_user')
        st.text_input('Password',type='password',key='db_password')
        st.caption('Password stays in this local server session and is never written to request traces.')
        st.number_input('Maximum returned rows',min_value=1,max_value=10000,value=100,key='max_rows')
        st.checkbox('Execute read-only SQL',value=True,key='execute_query')
        st.caption('Complex questions can take several minutes on the local CPU model.')
    with st.form('new_query'):
        question=st.text_area('Your question',placeholder='How many orders are recorded?',key='question')
        submitted=st.form_submit_button('Run question',key='run_question')
    if submitted:
        if not question.strip():
            st.warning('Enter a question first.')
        else:
            st.session_state.pop('result',None)
            def submit(progress):
                controller,identity,trace_root=make_controller(password=st.session_state['db_password'],
                    host=st.session_state['db_host'],port=st.session_state['db_port'],
                    database=st.session_state['db_database'],user=st.session_state['db_user'],
                    max_rows=st.session_state['max_rows'],on_event=progress)
                st.session_state['controller']=controller
                st.session_state['identity']=identity
                st.session_state['trace_root']=trace_root
                request=QueryRequest(question=question,database_id='olist_primary',access_context=identity)
                st.session_state['active_question']=question
                return controller.run(request,execute=st.session_state['execute_query'])
            run_action(submit)
    result=st.session_state.get('result')
    if result:
        if result.clarification:
            with st.form('clarify_'+result.trace_id):
                st.subheader('Clarify your request')
                st.write(result.clarification.instruction)
                selected=st.multiselect('Columns to display',options=result.clarification.selectable_columns,
                    key='columns_'+result.trace_id) if result.clarification.projections_required else []
                revised=st.text_input('Restate the complete question (optional when choosing columns)',key='revised_'+result.trace_id)
                accepted=st.form_submit_button('Continue request',key='continue_request')
            if accepted:
                def resume(progress):
                    controller=st.session_state['controller'];controller.on_event=progress
                    answer=ClarificationAnswer(revised_question=revised.strip() or None,projections=tuple(selected) or None)
                    resumed=controller.clarify(result.trace_id,answer,access_context=st.session_state['identity'])
                    if answer.revised_question:
                        st.session_state['active_question']=answer.revised_question
                    return resumed
                run_action(resume)
                next_result=st.session_state.get('result')
                if next_result and next_result.trace_id!=result.trace_id:
                    st.rerun()
                result=next_result
        st.text('Request: '+st.session_state.get('active_question',''))
        render_result(result)


if __name__=='__main__':
    main()
