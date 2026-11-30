"""Offline verification of gate admission and dependency reporting."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
from subprocess import CompletedProcess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from run_local_gates import FINISH_RECOVERY_SOURCES, PIN, PROXY_CONTRACT, TEAM_WIRE_CONTRACT
from run_local_gates import Gate, candidate_fingerprint, existing_python, git, main, run, run_in_order


class SchedulerTests(unittest.TestCase):
    def test_python_entry_point_does_not_resolve_symlinks(self):
        with TemporaryDirectory(prefix='gtn-python-path-') as temp:
            executable = Path(temp) / 'venv-python'
            executable.touch()
            expected = executable.absolute()
            with patch.object(Path, 'resolve', side_effect=AssertionError('interpreter path was resolved')):
                self.assertEqual(existing_python(str(executable)), expected)

    def test_frozen_failure_does_not_start_candidate_or_skip_independent_gate(self):
        gates = [Gate('aa', ('aa',)), Gate('ab', ('ab',), dependencies=('aa',)), Gate('unit', ('unit',))]
        def observed(gate, verbose):
            return {'gate': gate.name, 'status': 'FAIL' if gate.name == 'aa' else 'PASS'}
        screen = io.StringIO()
        with patch('run_local_gates.run', side_effect=observed) as perform, redirect_stdout(screen):
            result = run_in_order(gates, False)
        self.assertEqual([entry['status'] for entry in result], ['FAIL', 'NOT_RUN', 'PASS'])
        self.assertEqual([call.args[0].name for call in perform.call_args_list], ['aa', 'unit'])
        self.assertIn('prerequisite did not pass: aa', result[1]['reason'])
        self.assertIn('NOT_RUN ab', screen.getvalue())

    def test_pass_is_the_only_prerequisite_status_that_admits_candidate(self):
        for initial in ('PASS', 'FAIL', 'NOT_RUN'):
            with self.subTest(initial=initial):
                gates = [Gate('aa', ('aa',) if initial != 'NOT_RUN' else None),
                         Gate('ab', ('ab',), dependencies=('aa',))]
                recorded = []
                def observed(gate, verbose):
                    recorded.append(gate.name)
                    return {'gate': gate.name, 'status': initial if gate.name == 'aa' else 'PASS'}
                with patch('run_local_gates.run', side_effect=observed), redirect_stdout(io.StringIO()):
                    result = run_in_order(gates, True)
                expected = 'PASS' if initial == 'PASS' else 'NOT_RUN'
                self.assertEqual([item['status'] for item in result], [initial, expected])
                self.assertEqual(recorded, ['aa', 'ab'] if initial == 'PASS' else ['aa'])

    def test_invalid_gate_order_fails_before_candidate_dispatch(self):
        with patch('run_local_gates.run') as perform, self.assertRaisesRegex(RuntimeError, 'invalid gate order: ab'):
            run_in_order([Gate('ab', ('ab',), dependencies=('aa',))], False)
        perform.assert_not_called()

    def test_only_ab_without_current_run_aa_rejected_before_startup(self):
        for name in ('proxy-host', 'team-wire'):
            with self.subTest(gate=name):
                args = ['gates', '--with-reconnect', '--only', name + '-ab']
                with patch.object(sys, 'argv', args), patch('run_local_gates.check_git') as inspect, \
                        redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as failure:
                    main()
                inspect.assert_not_called()
                self.assertEqual(failure.exception.code, 2)
                self.assertIn(f'requires --only {name}-aa in the same run', error.getvalue())


    def test_proxy_requires_matching_frozen_receipt_in_aa_and_ab(self):
        for stage in ('aa', 'ab'):
            name = 'proxy-host-' + stage
            marker = f'{stage.upper()} PASS {PROXY_CONTRACT}'
            for text, accepted in ((marker + '\n', True), (marker[:-1] + '0\n', False), ('no receipt\n', False)):
                with self.subTest(stage=stage, accepted=accepted), redirect_stdout(io.StringIO()), patch(
                        'run_local_gates.subprocess.run', return_value=CompletedProcess([], 0, stdout=text)):
                    receipt = run(Gate(name, ('stub',)), False)
                self.assertEqual(receipt['status'], 'PASS' if accepted else 'FAIL')
                self.assertEqual(receipt.get('proxy_contract_sha256'), PROXY_CONTRACT if accepted else None)


    def test_four_seat_receipt_checks_exact_frozen_hash_and_adapter_exclusion(self):
        counts = {'guests': 4, 'rooms': 2, 'plays': 2, 'responses': 2, 'direct_refills': 8, 'packets': 66}
        for stage, mode, labels in (('aa', 'oracle-aa', ('oracle', 'oracle-repeat')),
                                    ('ab', 'candidate', ('candidate-off', 'candidate-on'))):
            for failure in ('', 'sha', 'adapter', 'count', 'missing'):
                with self.subTest(stage=stage, failure=failure):
                    arms = [dict(arm=label, feature_active=stage == 'ab' and i == 1, coalesce_ms=60,
                                 counts=counts, adapter_calls=0, legacy_log_calls=32)
                            for i, label in enumerate(labels)]
                    doc = dict(mode=mode, oracle_sha=PIN, contract_sha256=TEAM_WIRE_CONTRACT, arms=arms)
                    if failure == 'sha':
                        doc['contract_sha256'] = '0' * 64
                    if failure == 'adapter':
                        arms[1]['adapter_calls'] = 1
                    if failure == 'count':
                        arms[1]['counts'] = {**counts, 'direct_refills': 7}
                    text = 'progress\n' + json.dumps(doc) + '\n' if failure != 'missing' else 'no receipt\n'
                    with redirect_stdout(io.StringIO()), patch('run_local_gates.subprocess.run',
                            return_value=CompletedProcess([], 0, stdout=text)):
                        result = run(Gate('team-wire-' + stage, ('stub',)), False)
                    self.assertEqual(result['status'], 'FAIL' if failure else 'PASS')
                    self.assertEqual(result.get('team_wire_sha256'), None if failure else TEAM_WIRE_CONTRACT)


    def test_joint_recovery_needs_all_fresh_arms_verified_seats_and_matching_sources(self):
        with TemporaryDirectory(prefix='gtn-finish-receipt-') as temp:
            source = b'# receipt fixture only\n'
            root = Path(temp)
            for name in FINISH_RECOVERY_SOURCES:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(source)
            sums = dict.fromkeys(FINISH_RECOVERY_SOURCES, hashlib.sha256(source).hexdigest())
            for failure in ('', 'no-candidate', 'stale-source', 'unverified-seat', 'missing-wal', 'reused-id'):
                with self.subTest(failure=failure):
                    arms = {label: {'finish_seconds': 1.0, 'recovery_seconds': 1.0}
                            for label in ('oracle', 'oracle-repeat', 'candidate') if failure != 'no-candidate' or label != 'candidate'}
                    observed = dict(seats=[{'verified_secure_session': True},
                                           {'verified_secure_session': failure != 'unverified-seat'}],
                                    next_match_id=1 if failure == 'reused-id' else 2, restored_from_wal=True)
                    doc = dict(status='PASS', oracle=PIN, arms=arms, observed=observed, match_id=1, replay_id=1,
                               wal_main_vs_backup_terminal_rows=[0, 0 if failure == 'missing-wal' else 1],
                               candidate_source_sha256={**sums, 'app.py': '0' * 64} if failure == 'stale-source' else sums,
                               normalized_finish_sha256='a' * 64, normalized_recovery_sha256='b' * 64)
                    with redirect_stdout(io.StringIO()), patch('run_local_gates.ROOT', root), patch(
                            'run_local_gates.subprocess.run', return_value=CompletedProcess([], 0, stdout=json.dumps(doc))):
                        result = run(Gate('finish-recovery', ('stub',)), False)
                    self.assertEqual(result['status'], 'FAIL' if failure else 'PASS')
                    self.assertEqual(result.get('finish_recovery', {}).get('verified_seats'), None if failure else 2)


class FingerprintTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='gtn-fingerprint-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        git(self.root, '-c', 'core.autocrlf=false', 'init', '--quiet', '--template=')
        self.item = self.root / 'tracked path.txt'
        self.item.write_bytes(b'base\n')
        (self.root / '.gitignore').write_bytes(b'*.ignored\n')
        git(self.root, 'add', '--', self.item.name, '.gitignore')
        git(self.root, '-c', 'user.name=GTN fixture', '-c', 'user.email=fixture@example.invalid',
            '-c', 'commit.gpgSign=false', 'commit', '--quiet', '-m', 'fixture base')

    def test_stage_identity_changes_with_identical_worktree_bytes(self):
        self.item.write_bytes(b'staged A\n')
        git(self.root, 'add', '--', self.item.name)
        self.item.write_bytes(b'worktree\n')
        first = candidate_fingerprint(self.root)
        self.item.write_bytes(b'staged B\n')
        git(self.root, 'add', '--', self.item.name)
        self.item.write_bytes(b'worktree\n')
        second = candidate_fingerprint(self.root)
        self.assertEqual(first[0], second[0])
        self.assertNotEqual(first[1], second[1])
        self.assertEqual(second, candidate_fingerprint(self.root))

    def test_untracked_bytes_and_mode_are_bound_but_ignored_output_is_not(self):
        original = candidate_fingerprint(self.root)
        (self.root / 'probe.ignored').write_bytes(b'ignored evidence')
        self.assertEqual(original, candidate_fingerprint(self.root))
        new = self.root / 'new path.txt'
        new.write_bytes(b'first')
        first = candidate_fingerprint(self.root)
        new.write_bytes(b'second')
        second = candidate_fingerprint(self.root)
        self.assertNotEqual(first, second)
        new.unlink()
        self.assertEqual(original, candidate_fingerprint(self.root))
        git(self.root, 'update-index', '--chmod=+x', '--', self.item.name)
        self.assertEqual(self.item.read_bytes(), b'base\n')
        self.assertNotEqual(original, candidate_fingerprint(self.root))


if __name__ == '__main__':
    unittest.main(verbosity=2)
