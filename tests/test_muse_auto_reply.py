import unittest

from runner.muse import AUTO_REPLY, AUTO_REPLY_TAG, needs_answer, reply_problem


class MuseAutoReplyTests(unittest.TestCase):
    def test_questions_get_answered(self):
        for text in ("Bạn muốn video dài bao lâu, 5 hay 10 giây?",
                     "Mình có thể tạo video này. Bạn có muốn thêm nhạc nền không?",
                     "Would you like me to make it in 16:9?", "Vui lòng xác nhận phong cách bạn thích"):
            self.assertTrue(needs_answer(text), text)

    def test_refusal_quota_and_normal_replies_are_not_answered(self):
        for text in ("Mình không thể tạo video này vì vi phạm chính sách. Bạn muốn thử nội dung khác?",  # từ chối: không ép
                     "Bạn đã hết lượt tạo video hôm nay. Bạn có muốn nâng cấp?",                       # hết hạn mức
                     "Đây là video của bạn.", "", "ok"):
            self.assertFalse(needs_answer(text), text)

    def test_only_text_after_own_reply_counts(self):
        self.assertFalse(needs_answer("Bạn muốn 16:9 hay 9:16? " + AUTO_REPLY + " Đang tạo video cho bạn."))
        self.assertTrue(needs_answer("Bạn muốn 16:9? " + AUTO_REPLY + " Bạn có muốn thêm hiệu ứng chậm không?"))

    def test_helper_out_of_turns_is_not_account_quota(self):
        """Câu trả lời thật ngày 01/01/2027: Muse đã nhận làm, tool từng khóa nhầm tài khoản 24 giờ."""
        for text in ("Tôi sẽ giao video vịt vàng 9:16, 5 giây cho đệ 1 trước duy nhé; đệ 1 hết lượt thì tự chuyển đệ tiếp theo, "
                     "xong gửi ngay về đây.", "Đệ 2 đã hết lượt, đang chuyển cho đệ khác"):
            self.assertIsNone(reply_problem(text), text)
        for text in ("Bạn đã hết lượt tạo video hôm nay.", "Hết hạn mức tạo video, sẽ được đặt lại 17/11.",
                     "You've reached your weekly limit.", "Đệ 1 hết lượt, chuyển đệ khác.\nBạn đã đạt giới hạn tạo video hôm nay."):
            self.assertEqual(reply_problem(text)[1], "limited", text)

    def test_own_reply_never_looks_like_an_error(self):
        self.assertIsNone(reply_problem(AUTO_REPLY))
        self.assertTrue(AUTO_REPLY.startswith(AUTO_REPLY_TAG))


if __name__ == "__main__":
    unittest.main()
