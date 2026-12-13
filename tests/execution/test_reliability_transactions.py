"""Boundary regressions use mock drivers and real local OS file locks only."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE));sys.path.insert(0,str(HERE.parents[1]))
import helpers
from zhike.execution import coordinated_motion as cm
from zhike.execution.errors import InvalidCommand, JournalError, CommandConflict
from zhike.execution.journal import Journal


class TransactionsTests(unittest.TestCase):
    def blocked(self):
        adapter,clock,config=helpers.make_adapter();entered=threading.Event();release=threading.Event()
        calls=[]
        def run(*args,**kwargs):
            calls.append(1);entered.set();release.wait(5)
            return {"state":"unknown","task_results":{}}
        adapter.driver.submit_skill=run
        self.addCleanup(adapter.close);self.addCleanup(release.set)
        command=helpers.batch_command("active",[helpers.task("a","S1","D_LEFT","left")])
        adapter.submit(command,1000);self.assertTrue(entered.wait(2))
        return adapter,clock,command,calls

    def test_invalid_resubmit_does_not_relabel_running_motion(self):
        adapter,clock,command,calls=self.blocked()
        bad=dict(command,action="point")
        self.assertEqual(adapter.submit(bad,1001)["error_code"],"COMMAND_CONFLICT")
        self.assertEqual(adapter.poll("active")["state"],"running")
        self.assertEqual(adapter.journal.get("active")["state"],"running")
        self.assertEqual(len(calls),1)

    def test_valid_conflict_and_duplicate_never_overwrite_live_feedback(self):
        adapter,clock,command,calls=self.blocked()
        before=adapter.executor._live_record("active")
        changed=copy.deepcopy(command);changed["tasks"][0]["source_id"]="S2"
        self.assertEqual(adapter.submit(changed,1001)["error_code"],"COMMAND_CONFLICT")
        self.assertEqual(adapter.submit(command,1002)["state"],"running")
        self.assertEqual(adapter.executor._live_record("active"),before)

    def test_caller_mutation_does_not_change_reserved_payload(self):
        adapter,clock,command,calls=self.blocked()
        command["tasks"][0]["source_id"]="S99"
        self.assertEqual(adapter.journal.get("active")["payload"]["tasks"][0]["source_id"],"S1")

    def test_parallel_same_id_submissions_only_reserve_one_job(self):
        adapter,clock,command,calls=self.blocked()
        threads=[threading.Thread(target=adapter.submit,args=(copy.deepcopy(command),1001)) for _ in range(6)]
        for t in threads:t.start()
        for t in threads:t.join(3);self.assertFalse(t.is_alive())
        self.assertEqual(len(calls),1)
        self.assertEqual(sum(e["type"]=="reserve" for e in adapter.journal.get("active")["events"]),1)

    def test_stop_of_terminal_command_does_not_stop_another_motion(self):
        adapter,clock,command,calls=self.blocked()
        adapter.journal.reserve_command("old",{"action":"old"},0)
        adapter.journal.record_state("old","completed","done")
        with patch.object(adapter.driver,"stop") as stop:
            result=adapter.request_stop("old",1003)
        stop.assert_not_called();self.assertEqual(result["error_code"],"STOP_NOT_ACTIVE")
        self.assertFalse(adapter.executor._stop_flag("active"))

    def test_two_journal_clients_detect_conflicting_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/"journal.jsonl");first=Journal(path,False);second=Journal(path,False)
            first.reserve_command("same",{"target":1},0)
            with self.assertRaises(CommandConflict):second.reserve_command("same",{"target":2},0)
            self.assertEqual(second.reserve_command("same",{"target":1},0)["status"],"duplicate")
            self.assertEqual(len(Path(path).read_text().splitlines()),1)

    def test_two_clients_refresh_each_others_feedback(self):
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/"journal.jsonl");a,b=Journal(path,False),Journal(path,False)
            a.reserve_command("a",{},0);b.record_state("a","running","current")
            self.assertEqual(a.get("a")["state"],"running")
            a.record_state("a","completed","done")
            self.assertEqual(b.get("a")["state"],"completed")

    def test_subprocess_duplicate_observes_same_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/"journal.jsonl");Journal(path,False).reserve_command("same",{"x":1},0)
            code="from zhike.execution.journal import Journal;import sys;print(Journal(sys.argv[1],False).reserve_command('same',{'x':1},0)['status'])"
            result=subprocess.run([sys.executable,"-c",code,path],cwd=HERE.parents[1],capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(result.stdout.strip(),"duplicate")

    def test_second_adapter_cannot_recover_a_live_owners_jobs(self):
        adapter,clock,command,calls=self.blocked()
        config=dict(adapter.config);config["journal"]=dict(config["journal"],recover_on_startup=True)
        from zhike.execution import RobotAdapter
        with self.assertRaises(JournalError):RobotAdapter(config)
        self.assertEqual(adapter.journal.get("active")["state"],"running")

    def test_owner_can_be_reacquired_after_worker_closes(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter,clock,config=helpers.make_adapter(directory);adapter.close()
            second,_,_=helpers.make_adapter(directory);second.close()

    def test_constructor_failure_releases_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("zhike.execution.adapter.create_driver",side_effect=ValueError("injected")):
                with self.assertRaises(ValueError):helpers.make_adapter(directory)
            adapter,_,_=helpers.make_adapter(directory);adapter.close()

    def test_explicit_owner_lock_covers_distinct_ledger_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            owner=str(Path(directory)/"robot.owner")
            a,_,_=helpers.make_adapter(str(Path(directory)/"a"),control_owner_lock=owner)
            try:
                with self.assertRaises(JournalError):helpers.make_adapter(str(Path(directory)/"b"),control_owner_lock=owner)
            finally:a.close()

    def test_low_speed_is_rejected_without_automatic_increase(self):
        with self.assertRaises(InvalidCommand):cm.clamp_speed(.01,cm.DEFAULT_LIMITS)
        self.assertEqual(cm.clamp_speed(.1,cm.DEFAULT_LIMITS)[0],.1)
        self.assertEqual(cm.clamp_speed(2,cm.DEFAULT_LIMITS)[0],1)

    def test_nonpositive_and_nonfinite_timing_is_rejected(self):
        for key in ("timeout_s","poll_ms"):
            for value in (0,-1,float("nan"),float("inf"),True):
                with self.subTest(key=key,value=value),self.assertRaises(InvalidCommand):cm.validate_stage_timing({key:value})
        for key in ("duration_s","expires_s"):
            for value in (0,-1):
                with self.subTest(key=key,value=value),self.assertRaises(InvalidCommand):
                    cm.compile_joint_stage({"arms":["left"],"named":{"left_elbow_pitch":-.1},key:value})

    def test_boolean_joint_angle_rejected(self):
        with self.assertRaises(InvalidCommand):
            cm.compile_joint_stage({"arms":["left"],"named":{"left_elbow_pitch":True}})

    def test_cross_process_owner_lock_is_exclusive_and_os_releases_it(self):
        from zhike.execution.file_lock import ProcessLease
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/"owner.lock")
            code="from zhike.execution.file_lock import ProcessLease;import sys;lease=ProcessLease(sys.argv[1]).acquire();print('ready',flush=True);sys.stdin.read()"
            child=subprocess.Popen([sys.executable,"-c",code,path],cwd=HERE.parents[1],
                                   stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(),"ready")
                with self.assertRaises(JournalError):ProcessLease(path).acquire()
            finally:
                child.terminate();child.communicate(timeout=5)
            with ProcessLease(path):pass

    def test_direct_journal_freezes_payload_and_rejects_nonfinite_json(self):
        with tempfile.TemporaryDirectory() as directory:
            journal=Journal(str(Path(directory)/"j.jsonl"),False)
            payload={"target":[1]};journal.reserve_command("a",payload,0);payload["target"][0]=99
            self.assertEqual(journal.get("a")["payload"]["target"],[1])
            feedback={"state":"running","task_results":[{"state":"running"}]}
            journal.record_feedback("a",feedback);feedback["state"]="completed"
            feedback["task_results"][0]["state"]="completed"
            self.assertEqual(journal.get("a")["state"],"running")
            self.assertEqual(journal.get("a")["task_results"][0]["state"],"running")
            with self.assertRaises(JournalError):journal.reserve_command("b",{"q":float("nan")},0)

    def test_submillisecond_poll_is_rejected_instead_of_busy_looping(self):
        with self.assertRaises(InvalidCommand):cm.validate_stage_timing({"poll_ms":.1})

    def test_nonfinite_speed_interval_is_rejected(self):
        with self.assertRaises(InvalidCommand):cm.clamp_speed(.1,{"speed_scale_min":float("nan")})

    def test_late_invalid_gripper_stage_rejects_before_any_motion(self):
        for invalid in ({"kind":"gripper_set","arms":["left"],"opening_m":.2},
                        {"kind":"not_a_skill","arms":["left"]},
                        {"kind":"gripper_open","arms":["left"],"timeout_s":float("nan")}):
            profile={"profile_id":"bad.mock","skill":"deliver","simulated":True,"validated":False,
                     "requires":{"routes":False},"stages":[{"kind":"joint","arms":["left"],
                     "named":{"left_elbow_pitch":-.1}},invalid]}
            adapter,_,_=helpers.make_adapter(skills={"profiles":{"bad.mock":profile}})
            try:
                command=helpers.batch_command("bad",[helpers.task("a","S1","D_LEFT","left",profile="bad.mock")])
                self.assertEqual(adapter.submit(command,0)["state"],"rejected")
                self.assertEqual(adapter.driver.transport().submissions,[])
            finally:adapter.close()

    def test_concurrent_cooperating_journal_writers_preserve_all_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/"j.jsonl");clients=[Journal(path,False),Journal(path,False)]
            errors=[]
            def write(index):
                try:
                    for n in range(20):clients[index].reserve_command(str(index)+"-"+str(n),{"n":n},n)
                except Exception as exc:errors.append(exc)
            threads=[threading.Thread(target=write,args=(i,)) for i in range(2)]
            for t in threads:t.start()
            for t in threads:t.join(5);self.assertFalse(t.is_alive())
            self.assertEqual(errors,[])
            self.assertEqual(len(clients[0].all_records()),40)
            self.assertEqual(len(clients[1].all_records()),40)
