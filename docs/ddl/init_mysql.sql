-- 一键建库脚本（MySQL 8.0+）
-- 由 scripts/export_db_design.py 从 ORM 元数据自动生成，请勿手工编辑。
--
-- 用法一（命令行）：
--   mysql --default-character-set=utf8mb4 -u<user> -p<pwd> < init_mysql.sql
-- 用法二（客户端）：把本文件拖进 Navicat / DBeaver 的查询窗口直接执行
--
-- 库名固定为 mbz；要换库名请改下面 CREATE DATABASE 与 USE 两行。
--
CREATE DATABASE IF NOT EXISTS `mbz`
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE `mbz`;


CREATE TABLE admin_audit_logs (
	id VARCHAR(36) NOT NULL COMMENT 'aud_xxx', 
	admin_id VARCHAR(36) NOT NULL COMMENT '操作人（adm_xxx）', 
	action VARCHAR(64) NOT NULL COMMENT '动作键，如 document.upload / index.activate', 
	target_type VARCHAR(32) NOT NULL COMMENT 'document / chunk / index / setting / user', 
	target_id VARCHAR(36) COMMENT '操作对象 ID', 
	result VARCHAR(16) NOT NULL COMMENT 'auditResult 枚举', 
	detail JSON COMMENT '元信息（不含资料正文、不含密钥）', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_admin_audit_logs_action ON admin_audit_logs (action);

CREATE INDEX ix_admin_audit_logs_admin_id ON admin_audit_logs (admin_id);

CREATE INDEX ix_admin_audit_logs_created_at ON admin_audit_logs (created_at);



CREATE TABLE admin_users (
	id VARCHAR(36) NOT NULL COMMENT 'adm_xxx', 
	username VARCHAR(64) NOT NULL COMMENT '登录名', 
	password_hash VARCHAR(255) NOT NULL COMMENT '口令哈希（永不出接口）', 
	display_name VARCHAR(64) NOT NULL COMMENT '展示名', 
	permissions JSON NOT NULL COMMENT 'adminPermission 键数组', 
	is_active BOOL NOT NULL COMMENT '停用后不可登录' DEFAULT '1', 
	last_login_at DATETIME COMMENT '最近登录时间（存 UTC）', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	updated_at DATETIME NOT NULL COMMENT '更新时间', 
	PRIMARY KEY (id), 
	UNIQUE (username)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;



CREATE TABLE chapters (
	id VARCHAR(32) NOT NULL COMMENT '外部透传：上游 chapterId', 
	course_id VARCHAR(32) NOT NULL COMMENT '所属课程（外部透传，学情按课程聚合用）', 
	document_id VARCHAR(36) NOT NULL COMMENT '所属文档', 
	title VARCHAR(255) NOT NULL COMMENT '章节标题', 
	content_md LONGTEXT COMMENT '整章 Markdown（保留标题与代码块）', 
	sort_order INTEGER NOT NULL COMMENT '顺序' DEFAULT '0', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_chapters_course_id ON chapters (course_id);

CREATE INDEX ix_chapters_document_id ON chapters (document_id);



CREATE TABLE courses (
	id VARCHAR(32) NOT NULL COMMENT '外部透传：上游 courseId', 
	name VARCHAR(255) NOT NULL COMMENT '课程名', 
	subject_id VARCHAR(36) COMMENT '一级分类', 
	subject_name VARCHAR(255) COMMENT '一级分类名', 
	sub_subject_id VARCHAR(36) COMMENT '二级分类', 
	sub_subject_name VARCHAR(255) COMMENT '二级分类名', 
	duration_minutes INTEGER NOT NULL COMMENT '时长（分钟）' DEFAULT '0', 
	cover_url VARCHAR(512) COMMENT '封面', 
	intro TEXT COMMENT '简介', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_courses_sub_subject_id ON courses (sub_subject_id);

CREATE INDEX ix_courses_subject_id ON courses (subject_id);



CREATE TABLE documents (
	id VARCHAR(36) NOT NULL COMMENT 'doc_xxx', 
	title VARCHAR(255) NOT NULL COMMENT '文档标题', 
	source_path VARCHAR(512) NOT NULL COMMENT 'data/docs/xxx.md', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;



CREATE TABLE kb_documents (
	id VARCHAR(36) NOT NULL COMMENT 'kbd_xxx', 
	kb_type VARCHAR(16) NOT NULL COMMENT 'kbType 枚举 sales/teaching', 
	title VARCHAR(255) NOT NULL COMMENT '展示标题', 
	file_name VARCHAR(512) NOT NULL COMMENT '原始文件名', 
	file_ext VARCHAR(16) NOT NULL COMMENT 'fileExt 枚举 pdf/md/txt', 
	file_size BIGINT NOT NULL COMMENT '字节', 
	storage_path VARCHAR(512) NOT NULL COMMENT '落盘相对路径', 
	course_id VARCHAR(32) COMMENT '外部透传（仅 teaching，可选绑定）', 
	chapter_id VARCHAR(32) COMMENT '外部透传（仅 teaching，可选绑定）', 
	page_count INTEGER NOT NULL COMMENT 'PDF 页数' DEFAULT '0', 
	chunk_count INTEGER NOT NULL COMMENT '切片数' DEFAULT '0', 
	status VARCHAR(16) NOT NULL COMMENT 'documentStatus 枚举', 
	error_message TEXT COMMENT '失败原因', 
	is_enabled BOOL NOT NULL COMMENT '是否参与检索' DEFAULT '1', 
	created_by VARCHAR(36) COMMENT '上传管理员 ID（adm_xxx）', 
	reviewed_by VARCHAR(36) COMMENT '审核管理员 ID（adm_xxx）', 
	reviewed_at DATETIME COMMENT '审核时间（存 UTC）', 
	review_comment TEXT COMMENT '审核意见', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	updated_at DATETIME NOT NULL COMMENT '更新时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_kb_documents_kb_type ON kb_documents (kb_type);

CREATE INDEX ix_kb_documents_status ON kb_documents (status);



CREATE TABLE kb_index_versions (
	id VARCHAR(36) NOT NULL COMMENT 'kbi_xxx', 
	kb_type VARCHAR(16) NOT NULL COMMENT 'kbType 枚举', 
	version_no INTEGER NOT NULL COMMENT '递增', 
	index_dir VARCHAR(512) NOT NULL COMMENT 'data/kb/{kbType}/index/{versionNo}', 
	model_name VARCHAR(255) NOT NULL COMMENT '建库时的 embedding 模型', 
	dim INTEGER NOT NULL COMMENT '向量维度', 
	chunk_count INTEGER NOT NULL COMMENT '切片数', 
	doc_count INTEGER NOT NULL COMMENT '资料数', 
	build_seconds NUMERIC(10, 3) NOT NULL COMMENT '建库耗时（秒）', 
	is_active BOOL NOT NULL COMMENT '当前生效（每库唯一）' DEFAULT '0', 
	built_at DATETIME NOT NULL COMMENT '建库时间', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id), 
	CONSTRAINT uq_kb_index_versions_kb_type_version_no UNIQUE (kb_type, version_no)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_kb_index_versions_kb_type ON kb_index_versions (kb_type);



CREATE TABLE kb_retrieval_settings (
	id VARCHAR(36) NOT NULL COMMENT 'kbs_xxx', 
	kb_type VARCHAR(16) NOT NULL COMMENT 'kbType 枚举（每库一行）', 
	threshold NUMERIC(4, 3) NOT NULL COMMENT '检索阈值 0~1', 
	top_k INTEGER NOT NULL COMMENT '召回条数 1~20', 
	updated_by VARCHAR(36) NOT NULL COMMENT '修改人（adm_xxx）', 
	updated_at DATETIME NOT NULL COMMENT '更新时间', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id), 
	CONSTRAINT uq_kb_retrieval_settings_kb_type UNIQUE (kb_type)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;



CREATE TABLE leads (
	id VARCHAR(36) NOT NULL COMMENT 'lead_xxx', 
	student_id VARCHAR(36) COMMENT '学生（游客为空）', 
	conversation_id VARCHAR(36) COMMENT '关联会话', 
	phone VARCHAR(32) COMMENT '联系电话', 
	wechat VARCHAR(64) COMMENT '微信', 
	intent_subject VARCHAR(255) COMMENT '意向方向', 
	intent_position VARCHAR(255) COMMENT '意向岗位', 
	channel VARCHAR(32) COMMENT 'leadChannel 枚举', 
	status VARCHAR(32) NOT NULL COMMENT 'leadStatus 枚举' DEFAULT 'new', 
	remark TEXT COMMENT '备注', 
	vip_reported BOOL NOT NULL COMMENT '是否已挂接 VIP 报到' DEFAULT '0', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	updated_at DATETIME NOT NULL COMMENT '更新时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_leads_conversation_id ON leads (conversation_id);

CREATE INDEX ix_leads_student_id ON leads (student_id);



CREATE TABLE practice_answers (
	id VARCHAR(36) NOT NULL COMMENT 'ans_xxx', 
	practice_id VARCHAR(36) NOT NULL COMMENT '所属练习', 
	question_id VARCHAR(36) NOT NULL COMMENT '题目', 
	student_id VARCHAR(36) NOT NULL COMMENT '学生', 
	answer_content JSON COMMENT '学生作答', 
	is_correct BOOL NOT NULL COMMENT '是否正确' DEFAULT '0', 
	score NUMERIC(4, 2) NOT NULL COMMENT '单题得分' DEFAULT '0', 
	feedback TEXT COMMENT '批改反馈', 
	answered_at DATETIME NOT NULL COMMENT '作答时间', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_practice_answers_practice_id ON practice_answers (practice_id);

CREATE INDEX ix_practice_answers_question_id ON practice_answers (question_id);

CREATE INDEX ix_practice_answers_student_id ON practice_answers (student_id);



CREATE TABLE practice_questions (
	id VARCHAR(36) NOT NULL COMMENT 'q_xxx', 
	practice_id VARCHAR(36) NOT NULL COMMENT '所属练习', 
	video_id VARCHAR(36) COMMENT '来源视频', 
	question_type VARCHAR(32) NOT NULL COMMENT 'multi_choice/short_answer/code_fill/scenario', 
	content JSON COMMENT '题干/选项/代码/场景', 
	reference_answer JSON COMMENT '参考答案', 
	explanation TEXT COMMENT '解析', 
	status VARCHAR(32) NOT NULL COMMENT 'questionStatus 枚举' DEFAULT 'active', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_practice_questions_practice_id ON practice_questions (practice_id);

CREATE INDEX ix_practice_questions_video_id ON practice_questions (video_id);



CREATE TABLE practice_sessions (
	id VARCHAR(36) NOT NULL COMMENT 'pr_xxx', 
	student_id VARCHAR(36) NOT NULL COMMENT '学生', 
	course_id VARCHAR(36) COMMENT '归属课程', 
	course_title VARCHAR(255) COMMENT '课程标题', 
	chapter_id VARCHAR(36) COMMENT '章节（章节考试用）', 
	session_type VARCHAR(32) NOT NULL COMMENT 'sessionType 枚举' DEFAULT 'practice', 
	video_ids JSON COMMENT '本次选中视频列表', 
	question_count INTEGER NOT NULL COMMENT '题目总数' DEFAULT '0', 
	correct_count INTEGER NOT NULL COMMENT '答对数' DEFAULT '0', 
	total_score NUMERIC(5, 2) COMMENT '百分制总分', 
	full_score NUMERIC(5, 2) NOT NULL COMMENT '恒为 100' DEFAULT '100', 
	started_at DATETIME NOT NULL COMMENT '开始时间', 
	submitted_at DATETIME COMMENT '提交时间', 
	status VARCHAR(32) NOT NULL COMMENT 'practiceStatus 枚举' DEFAULT 'in_progress', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	updated_at DATETIME NOT NULL COMMENT '更新时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_practice_sessions_chapter_id ON practice_sessions (chapter_id);

CREATE INDEX ix_practice_sessions_course_id ON practice_sessions (course_id);

CREATE INDEX ix_practice_sessions_student_id ON practice_sessions (student_id);



CREATE TABLE question_pool (
	id VARCHAR(36) NOT NULL, 
	course_id VARCHAR(36) NOT NULL, 
	chapter_id VARCHAR(36) NOT NULL, 
	question_type VARCHAR(32) NOT NULL, 
	fingerprint VARCHAR(64) NOT NULL, 
	video_id VARCHAR(36), 
	payload JSON NOT NULL, 
	difficulty VARCHAR(16), 
	evidence_verified BOOL NOT NULL DEFAULT '0', 
	semantic_verified BOOL NOT NULL DEFAULT '0', 
	use_count INTEGER NOT NULL DEFAULT '0', 
	last_used_at DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_question_pool_fingerprint UNIQUE (course_id, chapter_id, question_type, fingerprint)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_question_pool_chapter_id ON question_pool (chapter_id);

CREATE INDEX ix_question_pool_course_id ON question_pool (course_id);

CREATE INDEX ix_question_pool_question_type ON question_pool (question_type);



CREATE TABLE sales_messages (
	id VARCHAR(36) NOT NULL COMMENT 'msg_xxx', 
	conversation_id VARCHAR(36) NOT NULL COMMENT '会话归组（前端生成，conv_ 前缀）', 
	user_id VARCHAR(36) COMMENT '用户（游客咨询为空）', 
	`role` VARCHAR(16) NOT NULL COMMENT 'conversationRole 枚举', 
	message LONGTEXT NOT NULL COMMENT '消息正文', 
	sources JSON COMMENT 'assistant 消息的溯源数组（FAQ 来源）', 
	created_at DATETIME(6) NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_sales_messages_conversation_id ON sales_messages (conversation_id);

CREATE INDEX ix_sales_messages_user_id ON sales_messages (user_id);



CREATE TABLE student_courses (
	id VARCHAR(36) NOT NULL, 
	student_id VARCHAR(36) NOT NULL COMMENT '学生', 
	course_id VARCHAR(36) NOT NULL COMMENT '课程', 
	enrolled_at DATETIME NOT NULL COMMENT '报名时间', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_student_courses_course_id ON student_courses (course_id);

CREATE INDEX ix_student_courses_student_id ON student_courses (student_id);



CREATE TABLE student_video_progress (
	id VARCHAR(36) NOT NULL, 
	student_id VARCHAR(36) NOT NULL COMMENT '学生', 
	video_id VARCHAR(36) NOT NULL COMMENT '视频', 
	chapter_id VARCHAR(36) COMMENT '章节', 
	completed_at DATETIME COMMENT '学完时间', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_student_video_progress_chapter_id ON student_video_progress (chapter_id);

CREATE INDEX ix_student_video_progress_student_id ON student_video_progress (student_id);

CREATE INDEX ix_student_video_progress_video_id ON student_video_progress (video_id);



CREATE TABLE students (
	id VARCHAR(36) NOT NULL COMMENT 'stu_xxx', 
	name VARCHAR(64) NOT NULL COMMENT '姓名', 
	phone VARCHAR(32) COMMENT '手机号', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;



CREATE TABLE teaching_messages (
	id VARCHAR(36) NOT NULL COMMENT 'msg_xxx', 
	conversation_id VARCHAR(36) NOT NULL COMMENT '会话归组（前端生成，conv_ 前缀）', 
	user_id VARCHAR(36) COMMENT '学生（助教场景恒为 studentId）', 
	`role` VARCHAR(16) NOT NULL COMMENT 'conversationRole 枚举', 
	message LONGTEXT NOT NULL COMMENT '消息正文', 
	sources JSON COMMENT 'assistant 消息的溯源数组（课件位置 + 原文）', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_teaching_messages_conversation_id ON teaching_messages (conversation_id);

CREATE INDEX ix_teaching_messages_user_id ON teaching_messages (user_id);



CREATE TABLE videos (
	id VARCHAR(32) NOT NULL COMMENT '外部透传：上游 id（雪花 ID 字符串）', 
	course_id VARCHAR(32) NOT NULL COMMENT '所属课程（外部透传）', 
	chapter_id VARCHAR(32) COMMENT '所属章节（外部透传）', 
	title VARCHAR(255) NOT NULL COMMENT '视频标题', 
	video_source_id VARCHAR(64) COMMENT '上游视频源标识（透传，不使用）', 
	video_original_name VARCHAR(512) COMMENT '原始文件名（透传）', 
	sort_order INTEGER NOT NULL COMMENT '讲解顺序（上游 sort）' DEFAULT '0', 
	duration_seconds NUMERIC(10, 3) NOT NULL COMMENT '时长（浮点秒，D-15）' DEFAULT '0', 
	course_document LONGTEXT COMMENT '课件内容（出题上下文 FR-012）', 
	summary LONGTEXT COMMENT '知识点摘要（章节考试上下文 FR-036）', 
	status VARCHAR(32) COMMENT '上游状态（透传，不参与业务判断）', 
	progress NUMERIC(5, 3) COMMENT '上游观看进度（参考值）', 
	is_free BOOL NOT NULL COMMENT '是否免费' DEFAULT '0', 
	play_count INTEGER NOT NULL COMMENT '播放次数（透传）' DEFAULT '0', 
	size INTEGER COMMENT '文件大小（透传）', 
	version INTEGER COMMENT '版本号（透传）', 
	doc_title VARCHAR(255) COMMENT '关联文档标题（透传）', 
	doc_url VARCHAR(512) COMMENT '关联文档地址（透传）', 
	created_at DATETIME NOT NULL COMMENT '上游创建时间（存 UTC）', 
	updated_at DATETIME NOT NULL COMMENT '上游修改时间', 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_videos_chapter_id ON videos (chapter_id);

CREATE INDEX ix_videos_course_id ON videos (course_id);



CREATE TABLE kb_chunks (
	id VARCHAR(36) NOT NULL COMMENT 'kbc_xxx', 
	document_id VARCHAR(36) NOT NULL COMMENT '所属资料（kbd_xxx）', 
	kb_type VARCHAR(16) NOT NULL COMMENT 'kbType 枚举（冗余，加速按库筛选）', 
	seq INTEGER NOT NULL COMMENT '文档内顺序', 
	text LONGTEXT NOT NULL COMMENT '切片正文（可人工编辑）', 
	heading_path VARCHAR(512) COMMENT '标题路径', 
	page_no INTEGER COMMENT 'PDF 页码', 
	char_count INTEGER NOT NULL COMMENT '字数（编辑后重算）', 
	is_enabled BOOL NOT NULL COMMENT '人工禁用后不进索引' DEFAULT '1', 
	created_at DATETIME NOT NULL COMMENT '创建时间', 
	updated_at DATETIME NOT NULL COMMENT '更新时间', 
	PRIMARY KEY (id), 
	CONSTRAINT fk_kb_chunks_document_id FOREIGN KEY(document_id) REFERENCES kb_documents (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE INDEX ix_kb_chunks_document_id ON kb_chunks (document_id);

CREATE INDEX ix_kb_chunks_kb_type ON kb_chunks (kb_type);

