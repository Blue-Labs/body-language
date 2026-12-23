import java.io.FileInputStream
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val keystorePropertiesFile = rootProject.file("keystore.properties")
val samsungHealthDataSdk = providers.gradleProperty("samsungHealthDataSdk").orNull?.let { path ->
    file(path).also { require(it.isFile) { "Samsung Health Data SDK AAR not found: $path" } }
}
val keystoreProperties = Properties()
if (keystorePropertiesFile.exists()) {
    keystoreProperties.load(FileInputStream(keystorePropertiesFile))
}

android {
    namespace = "org.blue_labs.bodylanguage"
    compileSdk = 36

    defaultConfig {
        applicationId = "org.blue_labs.bodylanguage"
        minSdk = if (samsungHealthDataSdk == null) 28 else 29
        targetSdk = 36
        versionCode = 8
        versionName = "0.1.7"
    }

    signingConfigs {
        create("release") {
            if (keystorePropertiesFile.exists()) {
                storeFile = file(keystoreProperties.getProperty("storeFile"))
                storePassword = keystoreProperties.getProperty("storePassword")
                keyAlias = keystoreProperties.getProperty("keyAlias")
                keyPassword = keystoreProperties.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            if (keystorePropertiesFile.exists()) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    sourceSets.getByName("main").java.srcDir(
        if (samsungHealthDataSdk != null) "src/samsungHealth/java" else "src/noSamsungHealth/java",
    )
}

dependencies {
    implementation("androidx.core:core-ktx:1.16.0")
    implementation("androidx.appcompat:appcompat:1.7.1")
    implementation("androidx.activity:activity-ktx:1.10.1")
    implementation("androidx.health.connect:connect-client:1.1.0")
    implementation("androidx.work:work-runtime-ktx:2.10.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-play-services:1.9.0")
    implementation("com.google.android.gms:play-services-wearable:19.0.0")
    if (samsungHealthDataSdk != null) {
        implementation(files(samsungHealthDataSdk))
        // The bare AAR does not declare its serialization dependencies.
        implementation("org.jetbrains.kotlin:kotlin-parcelize-runtime:2.1.21")
        implementation("com.google.code.gson:gson:2.11.0")
    }
}
