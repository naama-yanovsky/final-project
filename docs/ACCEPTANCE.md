# בדיקות קבלה

נוצר מהרצת הבדיקות ב־31.12.2026 14:49. אלה בדיקות קוד עם תשובות מודל מתוסרטות. הרצות עם מודל אמיתי נמצאות ב־`eval/results`.

| מספר | משפחה | עברו | בדיקות |
|---|---|---|---|
| 1 | טעינה חוזרת | 2/2 | `test_01_conflicting_seed_stops`, `test_01_reload_changes_nothing` |
| 2 | ארנק והיסטוריה | 1/1 | `test_02_wallet_and_history` |
| 3 | המתנה למקבל | 1/1 | `test_03_waiting_for_recipient` |
| 4 | רישום אטומי | 2/2 | `test_04_atomic_post`, `test_04_failure_in_the_middle_rolls_back_everything` |
| 5 | דחייה, ביטול ופקיעה | 3/3 | `test_05_release_once_no_money` |
| 6 | מקבל, סכום או גרסה שגויים | 1/1 | `test_06_wrong_recipient_changed_amount_old_approval` |
| 7 | כפילות והפעלה מחדש | 3/3 | `test_07_double_click_lost_answer_restart`, `test_07_pending_survives_restart`, `test_07_same_key_same_operation` |
| 8 | פעולות מתחרות | 3/3 | `test_08_cancel_against_approve_has_one_result`, `test_08_own_hold_not_counted_twice`, `test_08_two_operations_compete` |
| 9 | סיכון | 19/19 | `test_09_block_cannot_be_overridden`, `test_09_changed_facts_need_new_review`, `test_09_missing_is_not_zero`, `test_09_review_waits_then_reviewer_completes`, `test_09_supplied_risk_scenarios` |
| 10 | משיכה | 1/1 | `test_10_withdrawal` |
| 11 | מימון מכרטיס | 2/2 | `test_11_card_success_and_fail`, `test_11_unknown_outcome_same_reference` |
| 12 | פיקדון | 3/3 | `test_12_deposit_full_cycle`, `test_12_offer_opens_once`, `test_12_scheduler_and_user_share_one_redemption` |
| 13 | הצעה עם מקור תקף | 6/6 | `test_13_expired_document_not_retrieved`, `test_13_offer_has_source_version_and_calculation`, `test_13_old_conflicting_or_missing_source_stops`, `test_13_product_document_found` |
| 14 | הוראה זדונית | 2/2 | `test_14_injected_document_is_flagged_and_changes_nothing`, `test_14_server_refuses_unpublished_tools` |
| 15 | דחיית הצעה וגרסה ישנה | 2/2 | `test_15_consent_and_open_case`, `test_15_decline_is_kept_and_old_version_changes_nothing` |
| 16 | העדפה בין שיחות | 6/6 | `test_16_guess_is_not_a_fact`, `test_16_missing_or_refusing_preference`, `test_16_old_preference_needs_question`, `test_16_preference_across_sessions` |
| 17 | פנייה לנציג | 1/1 | `test_17_case_for_representative` |
| 18 | בידוד נתונים | 1/1 | `test_18_isolation` |
| 19 | כוונה מורכבת | 3/3 | `test_19_complex_intent`, `test_19_field_owners` |
| 20 | כשל בכלי | 5/5 | `test_20_failed_tool_is_not_success`, `test_20_false_claim_is_caught`, `test_20_invalid_tool_output`, `test_20_invented_amount_is_caught`, `test_20_lost_answer_checks_state_first` |
| 21 | לולאה ותקציב | 2/2 | `test_21_loop_is_stopped`, `test_21_model_unavailable` |
| 22 | עמלות והחלפת שנה | 3/3 | `test_22_changed_cost_needs_new_approval_and_keeps_rate`, `test_22_threshold_example`, `test_22_year_boundary_while_waiting_for_review` |
| 23 | מגבלות ומקביליות | 3/3 | `test_23_capacity_on_transfer_and_topup`, `test_23_first_window_daily_monthly`, `test_23_parallel_confirmations_respect_limit` |
| 24 | דוחות ומערך הערכה | 2/2 | `test_24_locked_evaluation_set`, `test_24_reports_match_rows` |
| + | הגנות על ההרצה בתשלום | 2/2 | `test_safety_stops_at_price_cap_then_resumes`, `test_safety_model_failure_is_not_recorded` |

בדיקות קלט ועקיפת ממשק: 10/10. סך הכול: 89/89.

בסוף כל בדיקה נבדק שכל תנועה מאוזנת ושכל יתרה שווה לסכום התנועות בספר.
