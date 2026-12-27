"""Compact shared job overview; explicit cooperative controls, no new service."""
import json
from datetime import datetime
import threading
import time
from tkinter import filedialog, messagebox, ttk, TclError

import customtkinter as ctk

from vhs_studio.i18n import translate
from vhs_studio.jobs import local_jobs
from vhs_studio.ui.ui_lifecycle import protect_window


def support_summary(record):
    """Allowlisted diagnostics: no footage, paths, filenames, notes or raw errors."""
    from vhs_studio.app_version import VERSION
    ending = record.get("completion") or {}
    return dict(format="VHS Studio support summary", version=VERSION,
                origin=record.get("origin", "api"), kind=record.get("kind"),
                running=record.get("running", False), outcome=ending.get("event"),
                successful=sum(r.get("status")=="Fertig" for r in record.get("results", [])),
                failed=sum(r.get("status")=="Fehler" for r in record.get("results", [])))


def open_jobs(parent, language="en", on_resume=None):
    def t(key): return translate(language, key)
    window=protect_window(ctk.CTkToplevel(parent))
    window.title(t('local_jobs.local_jobs'))
    window.geometry("850x510")
    window.minsize(650,380)
    window.transient(parent)
    ctk.CTkLabel(window,text=t('local_jobs.jobs_on_this_pc'),
                 font=("Inter",19,"bold")).pack(anchor="w",padx=20,pady=(18,4))
    intro=ctk.CTkLabel(window,text=t('local_jobs.gui_ai_api_and_login_startup'),wraplength=780,
        justify="left")
    intro.pack(anchor="w",padx=20,pady=(0,12))
    frame=ctk.CTkFrame(window)
    frame.pack(fill="both",expand=True,padx=20)
    columns=("created","origin","kind","status","results")
    tree=ttk.Treeview(frame,columns=columns,show="headings",selectmode="browse",style="VHS.Treeview")
    for name,title,width in zip(columns,
        [t('local_jobs.started'),t('local_jobs.origin'),t('local_jobs.task'),"Status",t('local_jobs.results')],
        (150,100,100,200,120)):
        tree.heading(name,text=title);tree.column(name,width=width,minwidth=60)
    tree.pack(side="left",fill="both",expand=True)
    scroll=ctk.CTkScrollbar(frame,orientation="vertical",command=tree.yview)
    scroll.pack(side="right",fill="y");tree.configure(yscrollcommand=scroll.set)
    notice=ctk.CTkLabel(window,text="",wraplength=780,justify="left")
    notice.pack(fill="x",padx=20,pady=6)
    bar=ctk.CTkFrame(window,fg_color="transparent");bar.pack(fill="x",padx=20,pady=(0,16))
    state={"records":{},"pending":False,"result":None,"next_refresh":0,"timer":None}
    snapshots=local_jobs.JobSnapshotReader()
    def destroyed(event):
        if event.widget is window:
            snapshots.close()
            if state["timer"] is not None:
                try:window.after_cancel(state["timer"])
                except TclError:pass
                state["timer"]=None
    window.bind("<Destroy>",destroyed,add="+")

    def selected():
        selection=tree.selection()
        return state["records"].get(selection[0]) if selection else None

    def controls(event=None):
        record=selected(); ending=(record or {}).get("completion") or {}
        live=bool(record and record["running"] and not ending and not state["pending"])
        pause.configure(state="normal" if live and record["kind"]=="processing" else "disabled")
        cancel.configure(state="normal" if live else "disabled")
        resume.configure(state="normal" if record and local_jobs.can_resume(record) and not state["pending"] else "disabled")
        report.configure(state="normal" if record else "disabled")

    def act(kind):
        record=selected()
        if not record:return
        if kind=="stop":
            if record.get('segment_suspend'):
                choice=messagebox.askyesnocancel(t('ui.stop_run'),t('ui.stop_run_choices'),
                                                 default=messagebox.YES,parent=window)
                if choice is None:return
                if choice:kind='suspend'
            elif not messagebox.askyesno(t('local_jobs.cancel_job'),
                    t('local_jobs.the_active_temporary_output_is_discarded'),parent=window):return
        state["pending"]=True;controls()
        def run():
            try:
                if kind=="resume":
                    if on_resume:
                        cfg=local_jobs.resume_config(record["id"])
                        state["result"]=(True,t('local_jobs.resumed_remaining_videos'),cfg)
                        return
                    from vhs_studio.mcp_server import serve
                    serve(request={"tool":"resume_job","arguments":{"job_id":record["id"]}})
                    text=t('local_jobs.resumed_remaining_videos')
                else:
                    result=local_jobs.signal(record["id"],kind)
                    text=t({'pause':'local_jobs.pause_requested_after_the_current_video',
                            'stop':'local_jobs.cancellation_requested','suspend':'ui.saving_for_resume'}[kind])
                state["result"]=(True,text,None)
            except Exception as error:state["result"]=(False,str(error),None)
        threading.Thread(target=run,daemon=True).start()

    def export_report():
        record=selected()
        if not record:return
        text=json.dumps(support_summary(record),ensure_ascii=False,indent=2)
        preview=protect_window(ctk.CTkToplevel(window));preview.title(t('local_jobs.review_support_summary'));preview.geometry("600x420")
        box=ctk.CTkTextbox(preview);box.pack(fill="both",expand=True,padx=16,pady=16)
        box.insert("1.0",text);box.configure(state="disabled")
        def save():
            path=filedialog.asksaveasfilename(parent=preview,defaultextension=".json",initialfile="VHS-Studio-support.json",filetypes=[("JSON","*.json")])
            if path:
                try:
                    from pathlib import Path
                    Path(path).write_text(text,encoding="utf8");preview.destroy()
                except OSError as error:messagebox.showerror("VHS Studio",str(error),parent=preview)
        ctk.CTkButton(preview,text=t('local_jobs.save_locally'),command=save).pack(padx=16,pady=(0,16))

    pause=ctk.CTkButton(bar,text=t('local_jobs.pause_after_video'),command=lambda:act("pause"),width=160)
    cancel=ctk.CTkButton(bar,text=t('ui.stop_run'),command=lambda:act("stop"),width=100)
    resume=ctk.CTkButton(bar,text=t('local_jobs.resume'),command=lambda:act("resume"),width=110)
    report=ctk.CTkButton(bar,text=t('local_jobs.support_summary'),command=export_report,width=150)
    for button in (pause,cancel,resume,report):button.pack(side="left",padx=(0,8))
    tree.bind("<<TreeviewSelect>>",controls)

    def refresh():
        if not window.winfo_exists():return
        snapshot=snapshots.take()
        if snapshot is not None:
            records,error=snapshot
            if error is not None:
                notice.configure(text=error)
            else:
                apply_snapshot(records)
        if state["result"]:
            ok,text,cfg=state["result"];state.update(result=None,pending=False)
            if ok and cfg is not None:
                try:on_resume(cfg)
                except Exception as error:text=str(error)
            notice.configure(text=text)
        if time.monotonic()>=state["next_refresh"] and snapshots.request():
            state["next_refresh"]=time.monotonic()+1.5
        controls();state["timer"]=window.after(100,refresh)

    def apply_snapshot(records):
        try:
            state["records"]={r["id"]:r for r in records}
            wanted=set(state["records"])
            for item in tree.get_children():
                if item not in wanted:tree.delete(item)
            for record in records:
                ending=record.get("completion") or {}
                status=t('job_observer.running') if record["running"] else {
                    "done":t('job_observer.completed'),"fatal":t('job_observer.failed'),"cancelled":t('job_observer.cancelled'),
                    "paused":t('job_observer.paused'),"plan":t('local_jobs.scanned')}.get(ending.get("event"),
                    t('job_observer.resumable' if local_jobs.can_resume(record) else 'job_observer.interrupted'))
                if ending.get("event")=="done" and ending.get("failed",0):status=t('local_jobs.completed_with_errors')
                values=(datetime.fromtimestamp(record["created"]).strftime("%Y-%m-%d %H:%M"),record.get("origin","api"),
                        t('local_jobs.scan') if record["kind"]=="scan" else t('job_observer.restoration'),status,
                        f'{sum(r.get("status")=="Fertig" for r in record["results"]) } / {len(record["results"])}')
                if tree.exists(record["id"]):tree.item(record["id"],values=values)
                else:tree.insert("","end",iid=record["id"],values=values)
        except (OSError,ValueError,KeyError) as error:notice.configure(text=str(error))
    def resized(event):
        if event.widget is window:
            width=max(320,window.winfo_width()-44)
            intro.configure(wraplength=width);notice.configure(wraplength=width)
    window.bind("<Configure>",resized,add="+")
    refresh()
    return window
